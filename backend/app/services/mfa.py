"""Two-factor authentication with time-based one-time codes (TOTP, RFC 6238): Google Authenticator,
Microsoft Authenticator, 1Password and similar apps.

- The shared secret is encrypted at rest (Fernet). The key is MFA_ENCRYPTION_KEY, or derived from JWT_SECRET.
- A code can be used once: the last accepted 30-second time step is stored.
- 8 one-time recovery codes are shown once at setup; only their SHA-256 hashes are kept.
- Wrong codes count towards the same account lockout as wrong passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import User
from . import audit

STEP = 30


class MFAError(ValueError):
    pass


def _fernet() -> Fernet:
    raw = settings.mfa_encryption_key or ("mfa:" + settings.jwt_secret)
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest()))


def _enc(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def _dec(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise MFAError("Two-factor secret can't be read (encryption key changed). Ask an admin to reset it.")


def required_for(user: User) -> bool:
    return user.role in settings.mfa_required_roles


def start_setup(db: Session, user: User) -> dict:
    """Create a new pending secret. Nothing changes until the user proves it works with a code."""
    secret = pyotp.random_base32()
    user.mfa_pending_enc = _enc(secret)
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=settings.mfa_issuer)
    return {"secret": secret, "otpauth_uri": uri}


def _match_totp(secret: str, code: str, last_step: int | None) -> int | None:
    """Return the matching time step (allowing one step of clock drift), or None."""
    code = code.strip().replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return None
    totp, now = pyotp.TOTP(secret), int(time.time()) // STEP
    for step in (now - 1, now, now + 1):
        if last_step is not None and step <= last_step:
            continue                                  # already used: blocks replay
        if hmac.compare_digest(totp.at(step * STEP), code):
            return step
    return None


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(code.strip().lower().replace("-", "").encode()).hexdigest()


def confirm_setup(db: Session, user: User, code: str) -> list[str]:
    if not user.mfa_pending_enc:
        raise MFAError("Start the setup first")
    secret = _dec(user.mfa_pending_enc)
    step = _match_totp(secret, code, None)
    if step is None:
        raise MFAError("That code didn't match. Check the time on your phone and try the newest code.")
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(8)]
    user.mfa_secret_enc, user.mfa_pending_enc = _enc(secret), None
    user.mfa_enabled, user.mfa_last_step = True, step
    user.mfa_recovery = [_recovery_hash(c) for c in codes]
    audit.record(db, user.id, "user.mfa_enabled", "user", user.id, {})
    return codes


def verify(db: Session, user: User, code: str) -> str:
    """Check a sign-in code or a recovery code. Returns 'totp' or 'recovery'. Raises MFAError."""
    if not user.mfa_enabled or not user.mfa_secret_enc:
        raise MFAError("Two-factor authentication is not set up")
    step = _match_totp(_dec(user.mfa_secret_enc), code, user.mfa_last_step)
    if step is not None:
        user.mfa_last_step = step
        return "totp"
    h = _recovery_hash(code)
    if h in (user.mfa_recovery or []):
        user.mfa_recovery = [x for x in user.mfa_recovery if x != h]       # one use each
        audit.record(db, user.id, "user.mfa_recovery_used", "user", user.id, {"left": len(user.mfa_recovery)})
        return "recovery"
    raise MFAError("Wrong code")


def disable(db: Session, user: User, actor: User) -> None:
    user.mfa_enabled, user.mfa_secret_enc, user.mfa_pending_enc = False, None, None
    user.mfa_recovery, user.mfa_last_step = [], None
    audit.record(db, actor.id, "user.mfa_disabled" if actor.id == user.id else "user.mfa_reset_by_admin",
                 "user", user.id, {})
