"""User accounts: sign-in with lockout, password rules, one-time reset / activation tokens, admin user management."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import Customer, PasswordToken, User
from ..security.auth import hash_password, verify_password
from . import audit, notifications

ROLES = ("analyst", "auditor", "admin", "customer")
TOKEN_MINUTES = {"reset": 30, "activate": 60 * 24 * 3}


class AccountError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def check_password_rules(pw: str) -> None:
    if len(pw) < 10:
        raise AccountError("Password must be at least 10 characters")
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw)):
        raise AccountError("Password must contain letters and numbers")
    if pw.lower() in {"password123", "demo1234demo", "qwerty12345"}:
        raise AccountError("Password is too common")


def authenticate(db: Session, email: str, password: str) -> User:
    """Raises AccountError with a generic message; locks the account after repeated failures."""
    user = db.execute(select(User).where(func.lower(User.email) == email.lower().strip())).scalar_one_or_none()
    if not user or not user.active:
        raise AccountError("Wrong email or password")
    check_not_locked(user)
    if not verify_password(password, user.password_hash):
        record_failure(db, user)
        raise AccountError("Wrong email or password")
    if not user.mfa_enabled:
        user.failed_logins, user.locked_until = 0, None
    return user


def check_not_locked(user: User) -> None:
    if user.locked_until and user.locked_until > _now():
        mins = int((user.locked_until - _now()).total_seconds() // 60) + 1
        raise AccountError(f"Too many failed attempts. Try again in {mins} minutes or reset your password.")


def record_failure(db: Session, user: User) -> None:
    """Wrong passwords and wrong two-factor codes share one counter."""
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= settings.login_max_failures:
        user.locked_until = _now() + timedelta(minutes=settings.login_lock_minutes)
        user.failed_logins = 0
        audit.record(db, user.id, "user.locked", "user", user.id, {"minutes": settings.login_lock_minutes})
    db.commit()


def issue_token(db: Session, user: User, purpose: str) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(PasswordToken(user_id=user.id, token_hash=hashlib.sha256(raw.encode()).hexdigest(), purpose=purpose,
                         expires_at=_now() + timedelta(minutes=TOKEN_MINUTES[purpose])))
    return raw


def use_token(db: Session, raw: str, new_password: str) -> User:
    check_password_rules(new_password)
    tok = db.execute(select(PasswordToken).where(
        PasswordToken.token_hash == hashlib.sha256(raw.encode()).hexdigest())).scalar_one_or_none()
    if not tok or tok.used_at or tok.expires_at < _now():
        raise AccountError("This link is invalid or has expired. Ask for a new one.")
    user = db.get(User, tok.user_id)
    if not user or not user.active:
        raise AccountError("This account is disabled")
    user.password_hash = hash_password(new_password)
    user.must_change_password, user.failed_logins, user.locked_until = False, 0, None
    tok.used_at = _now()
    # one use only: also retire any other open tokens for this user
    for other in db.execute(select(PasswordToken).where(PasswordToken.user_id == user.id,
                                                        PasswordToken.used_at.is_(None))).scalars():
        other.used_at = _now()
    audit.record(db, user.id, f"user.password_{tok.purpose}", "user", user.id, {})
    return user


def request_reset(db: Session, email: str) -> None:
    """Always succeeds from the caller's point of view, so it can't be used to find out which emails exist."""
    user = db.execute(select(User).where(func.lower(User.email) == email.lower().strip())).scalar_one_or_none()
    if not user or not user.active:
        return
    raw = issue_token(db, user, "reset")
    notifications.to_address(db, user.email, "Reset your password",
                             f"Hello {user.name},\n\nSomeone asked to reset the password for this account. The link "
                             f"below works once and expires in {TOKEN_MINUTES['reset']} minutes. If it wasn't you, "
                             f"ignore this email.", link=f"/reset?token={raw}")
    audit.record(db, "system", "user.reset_requested", "user", user.id, {})


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not verify_password(current, user.password_hash):
        raise AccountError("Current password is wrong")
    check_password_rules(new)
    user.password_hash, user.must_change_password = hash_password(new), False
    audit.record(db, user.id, "user.password_changed", "user", user.id, {})


def create_user(db: Session, actor: User, name: str, email: str, role: str, customer_id: Optional[str]) -> tuple[User, str]:
    """Admin creates an account. The new user gets an activation email to choose their own password."""
    email = email.lower().strip()
    if role not in ROLES:
        raise AccountError(f"Role must be one of {', '.join(ROLES)}")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise AccountError("Enter a valid email address")
    if db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none():
        raise AccountError("A user with this email already exists")
    if role == "customer":
        if not customer_id or not db.get(Customer, customer_id):
            raise AccountError("Customer logins must be linked to an existing customer id")
        if db.execute(select(User).where(User.customer_id == customer_id)).scalar_one_or_none():
            raise AccountError("This customer already has a login")
    else:
        customer_id = None
    user = User(id="USR-" + uuid.uuid4().hex[:8].upper(), name=name.strip()[:120], email=email, role=role,
                customer_id=customer_id, password_hash=hash_password(secrets.token_urlsafe(24)), active=True)
    db.add(user)
    db.flush()
    raw = issue_token(db, user, "activate")
    notifications.to_address(db, email, "Your account is ready",
                             f"Hello {user.name},\n\nAn account ({role}) was created for you on the Fraud Investigation "
                             f"Platform. Choose your password with the link below (valid for 3 days).",
                             link=f"/reset?token={raw}&activate=1")
    audit.record(db, actor.id, "user.created", "user", user.id, {"role": role, "customer_id": customer_id})
    return user, raw


def activate_customer(db: Session, customer_id: str, email: str) -> None:
    """Customer self-service: prove you are the customer by giving the email on file; an activation link is emailed
    there. Same response whether or not the details match."""
    cust = db.get(Customer, customer_id.strip().upper())
    if not cust or cust.email.lower() != email.lower().strip():
        audit.record(db, "system", "customer.activation_failed", "customer", customer_id[:30], {})
        return
    user = db.execute(select(User).where(User.customer_id == cust.id)).scalar_one_or_none()
    if user is None:
        if db.execute(select(User).where(func.lower(User.email) == cust.email.lower())).scalar_one_or_none():
            return
        user = User(id="USR-" + uuid.uuid4().hex[:8].upper(), name=cust.full_name, email=cust.email.lower(),
                    role="customer", customer_id=cust.id, password_hash=hash_password(secrets.token_urlsafe(24)))
        db.add(user)
        db.flush()
    raw = issue_token(db, user, "activate")
    notifications.to_address(db, user.email, "Set up your online disputes access",
                             f"Hello {user.name},\n\nUse the link below to choose a password for the disputes portal "
                             f"(valid for 3 days).", link=f"/reset?token={raw}&activate=1")
    audit.record(db, "system", "customer.activation_sent", "user", user.id, {})


def update_user(db: Session, actor: User, user_id: str, role: Optional[str], active: Optional[bool],
                name: Optional[str]) -> User:
    user = db.get(User, user_id)
    if not user:
        raise AccountError("User not found")
    changes = {}
    if user.id == actor.id and (active is False or (role and role != user.role)):
        raise AccountError("You can't disable yourself or change your own role")
    if role and role != user.role:
        if role not in ROLES or role == "customer" or user.role == "customer":
            raise AccountError("Staff roles can be changed between analyst, auditor and admin only")
        changes["role"] = [user.role, role]
        user.role = role
    if active is not None and active != user.active:
        if not active and user.role == "admin":
            admins = db.execute(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True))).scalar()
            if admins <= 1:
                raise AccountError("At least one active admin is required")
        changes["active"] = [user.active, active]
        user.active = active
    if name and name.strip() != user.name:
        changes["name"] = [user.name, name.strip()[:120]]
        user.name = name.strip()[:120]
    if changes:
        audit.record(db, actor.id, "user.updated", "user", user.id, changes)
    return user


def admin_reset(db: Session, actor: User, user_id: str) -> None:
    user = db.get(User, user_id)
    if not user:
        raise AccountError("User not found")
    raw = issue_token(db, user, "reset")
    user.locked_until, user.failed_logins = None, 0
    notifications.to_address(db, user.email, "Reset your password",
                             f"Hello {user.name},\n\nAn administrator started a password reset for your account. "
                             f"The link below works once and expires in {TOKEN_MINUTES['reset']} minutes.",
                             link=f"/reset?token={raw}")
    audit.record(db, actor.id, "user.reset_by_admin", "user", user.id, {})


def public(u: User) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "active": u.active,
            "customer_id": u.customer_id, "locked": bool(u.locked_until and u.locked_until > _now()),
            "must_change_password": u.must_change_password, "mfa_enabled": u.mfa_enabled,
            "created_at": u.created_at.isoformat() if u.created_at else None}
