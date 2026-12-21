"""Account routes: password reset, activation, change password, and admin user management."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db.models import Customer, Notification, User
from ...db.session import get_db
from ...config import settings
from fastapi.security import HTTPAuthorizationCredentials

from ...security.auth import bearer, current_user, decode_scoped, require, verify_password
from ...services import accounts, mfa, notifications

router = APIRouter(prefix="/api")
ADMIN = require("admin")


def _run(fn, db: Session, background: BackgroundTasks, *args):
    try:
        out = fn(db, *args)
    except accounts.AccountError as e:
        db.rollback()
        raise HTTPException(422, str(e))
    db.commit()
    background.add_task(notifications.dispatch_queued)
    return out


# --- self-service -----------------------------------------------------------------------------
class EmailIn(BaseModel):
    email: str = Field(max_length=200)


@router.post("/auth/forgot")
def forgot(body: EmailIn, background: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    _run(accounts.request_reset, db, background, body.email)
    return {"ok": True, "message": "If that email has an account, a reset link is on its way."}


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(max_length=200)


@router.post("/auth/reset")
def reset(body: ResetIn, background: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    user = _run(accounts.use_token, db, background, body.token, body.password)
    return {"ok": True, "email": user.email}


class ActivateIn(BaseModel):
    customer_id: str = Field(max_length=20)
    email: str = Field(max_length=200)


@router.post("/auth/activate")
def activate(body: ActivateIn, background: BackgroundTasks, db: Session = Depends(get_db)) -> dict:
    _run(accounts.activate_customer, db, background, body.customer_id, body.email)
    return {"ok": True, "message": "If those details match our records, we have emailed you a link to set your password."}


class ChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/auth/change-password")
def change(body: ChangeIn, background: BackgroundTasks, db: Session = Depends(get_db),
           user: User = Depends(current_user)) -> dict:
    _run(accounts.change_password, db, background, user, body.current_password, body.new_password)
    return {"ok": True}


# --- two-factor authentication ------------------------------------------------------------------
class MFAVerifyIn(BaseModel):
    mfa_token: str = Field(max_length=2000)
    code: str = Field(max_length=40)


@router.post("/auth/mfa/verify")
def mfa_verify(body: MFAVerifyIn, db: Session = Depends(get_db)) -> dict:
    """Step 2 of sign-in: a 6-digit code from the authenticator app, or a recovery code."""
    from .core import finish_login
    user = db.get(User, decode_scoped(body.mfa_token, ("mfa",))["sub"])
    if not user or not user.active:
        raise HTTPException(401, "Please sign in again")
    try:
        accounts.check_not_locked(user)
        method = mfa.verify(db, user, body.code)
    except accounts.AccountError as e:
        raise HTTPException(401, str(e))
    except mfa.MFAError as e:
        accounts.record_failure(db, user)
        raise HTTPException(401, str(e))
    out = finish_login(db, user, "mfa_" + method)
    if method == "recovery":
        out["recovery_codes_left"] = len(user.mfa_recovery)
    return out


def _setup_user(db: Session, creds: Optional[HTTPAuthorizationCredentials], mfa_token: Optional[str]) -> tuple[User, bool]:
    """Setup is allowed with a full session, or with the setup token from a sign-in that requires two-factor."""
    if mfa_token:
        user = db.get(User, decode_scoped(mfa_token, ("mfa_setup",))["sub"])
        if not user or not user.active:
            raise HTTPException(401, "Please sign in again")
        return user, True
    return current_user(creds, db), False


class MFASetupIn(BaseModel):
    mfa_token: Optional[str] = Field(None, max_length=2000)


@router.post("/auth/mfa/setup")
def mfa_setup(body: MFASetupIn, db: Session = Depends(get_db), creds=Depends(bearer)) -> dict:
    user, _ = _setup_user(db, creds, body.mfa_token)
    if user.mfa_enabled:
        raise HTTPException(409, "Two-factor authentication is already on")
    out = mfa.start_setup(db, user)
    db.commit()
    return out


class MFAEnableIn(BaseModel):
    code: str = Field(max_length=12)
    mfa_token: Optional[str] = Field(None, max_length=2000)


@router.post("/auth/mfa/enable")
def mfa_enable(body: MFAEnableIn, db: Session = Depends(get_db), creds=Depends(bearer)) -> dict:
    """Confirm the app works. Returns recovery codes (shown once). During a required setup, also signs in."""
    from .core import finish_login
    user, via_setup = _setup_user(db, creds, body.mfa_token)
    try:
        codes = mfa.confirm_setup(db, user, body.code)
    except mfa.MFAError as e:
        db.commit()
        raise HTTPException(422, str(e))
    out = {"recovery_codes": codes}
    if via_setup:
        out.update(finish_login(db, user, "mfa_setup"))
    else:
        db.commit()
    return out


class MFADisableIn(BaseModel):
    password: str = Field(max_length=200)
    code: str = Field(max_length=40)


@router.post("/auth/mfa/disable")
def mfa_disable(body: MFADisableIn, db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    if mfa.required_for(user):
        raise HTTPException(422, "Two-factor authentication is required for your role")
    if not verify_password(body.password, user.password_hash):
        accounts.record_failure(db, user)
        raise HTTPException(422, "Password is wrong")
    try:
        mfa.verify(db, user, body.code)
    except mfa.MFAError as e:
        accounts.record_failure(db, user)
        raise HTTPException(422, str(e))
    mfa.disable(db, user, user)
    db.commit()
    return {"ok": True}


# --- admin: users -----------------------------------------------------------------------------
@router.get("/users")
def list_users(q: str = "", role: Optional[str] = None, db: Session = Depends(get_db), _: User = Depends(ADMIN)) -> list[dict]:
    stmt = select(User).order_by(User.role, User.name).limit(500)
    if role:
        stmt = stmt.where(User.role == role)
    if q:
        stmt = stmt.where(User.name.ilike(f"%{q}%") | User.email.ilike(f"%{q}%") | User.customer_id.ilike(f"%{q}%"))
    return [accounts.public(u) for u in db.execute(stmt).scalars()]


class NewUserIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(max_length=200)
    role: str
    customer_id: Optional[str] = None


@router.post("/users")
def create_user(body: NewUserIn, background: BackgroundTasks, db: Session = Depends(get_db),
                admin: User = Depends(ADMIN)) -> dict:
    user, _ = _run(accounts.create_user, db, background, admin, body.name, body.email, body.role, body.customer_id)
    return accounts.public(user)


class UpdateUserIn(BaseModel):
    role: Optional[str] = None
    active: Optional[bool] = None
    name: Optional[str] = Field(None, max_length=120)


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UpdateUserIn, background: BackgroundTasks, db: Session = Depends(get_db),
                admin: User = Depends(ADMIN)) -> dict:
    return accounts.public(_run(accounts.update_user, db, background, admin, user_id, body.role, body.active, body.name))


@router.post("/users/{user_id}/reset")
def admin_reset(user_id: str, background: BackgroundTasks, db: Session = Depends(get_db), admin: User = Depends(ADMIN)) -> dict:
    _run(accounts.admin_reset, db, background, admin, user_id)
    return {"ok": True}


@router.post("/users/{user_id}/mfa-reset")
def admin_mfa_reset(user_id: str, db: Session = Depends(get_db), admin: User = Depends(ADMIN)) -> dict:
    """For a lost phone. If the role requires two-factor, the user sets it up again at their next sign-in."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(422, "Ask another admin to reset your own two-factor authentication")
    mfa.disable(db, user, admin)
    db.commit()
    return accounts.public(user)


@router.get("/customers/lookup/{customer_id}")
def customer_lookup(customer_id: str, db: Session = Depends(get_db), _: User = Depends(ADMIN)) -> dict:
    c = db.get(Customer, customer_id.strip().upper())
    if not c:
        raise HTTPException(404, "Customer not found")
    login = db.execute(select(User.id).where(User.customer_id == c.id)).scalar_one_or_none()
    return {"id": c.id, "name": c.full_name, "email": c.email, "has_login": login is not None}


# --- admin: outbox ---------------------------------------------------------------------------
@router.get("/outbox")
def outbox(channel: Optional[str] = None, status: Optional[str] = None, limit: int = Query(100, le=500),
           db: Session = Depends(get_db), _: User = Depends(ADMIN)) -> dict:
    stmt = select(Notification).where(Notification.channel != "in_app").order_by(Notification.id.desc()).limit(limit)
    if channel:
        stmt = stmt.where(Notification.channel == channel)
    if status:
        stmt = stmt.where(Notification.status == status)
    rows = []
    for n in db.execute(stmt).scalars():
        body = n.body
        # One-time links are secrets. Only show them when nothing was really sent and the app is a demo.
        if "/reset?token=" in body and not (settings.demo_mode and n.status == "logged"):
            body = body.split(settings.public_url + "/reset?token=")[0] + "[one-time link hidden]"
        rows.append({"id": n.id, "channel": n.channel, "to": notifications.mask_address(n.to_address),
                     "subject": n.subject, "body": body, "status": n.status, "error": n.error,
                     "dispute_id": n.dispute_id, "created_at": n.created_at.isoformat(),
                     "sent_at": n.sent_at.isoformat() if n.sent_at else None})
    return {"email_enabled": bool(settings.smtp_host), "sms_enabled": bool(settings.twilio_sid),
            "redirect": bool(settings.email_redirect_to), "messages": rows}


@router.post("/outbox/retry")
def outbox_retry(background: BackgroundTasks, db: Session = Depends(get_db), _: User = Depends(ADMIN)) -> dict:
    n = 0
    for row in db.execute(select(Notification).where(Notification.status.in_(["failed", "logged"]),
                                                     Notification.channel != "in_app")).scalars():
        row.status, n = "queued", n + 1
    db.commit()
    background.add_task(notifications.dispatch_queued, 500)
    return {"requeued": n}
