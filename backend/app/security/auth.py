"""Passwords (PBKDF2-SHA256), JWT tokens and role checks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import Callable

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import User
from ..db.session import get_db

ITERATIONS = 240_000
ROLES = ("analyst", "auditor", "admin")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_b64, dk_b64 = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt_b64), int(iters))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except Exception:
        return False


def create_token(user: User, scope: str | None = None) -> str:
    """Full session token, or (scope="mfa" / "mfa_setup") a 5-minute token that only allows the second sign-in step."""
    now = datetime.now(timezone.utc)
    minutes = 5 if scope else settings.jwt_expire_minutes
    payload = {"sub": user.id, "role": user.role, "name": user.name, "iat": now, "exp": now + timedelta(minutes=minutes)}
    if scope:
        payload["scope"] = scope
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_scoped(token: str, scopes: tuple[str, ...]) -> dict:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This sign-in step has expired. Please sign in again.")
    if payload.get("scope") not in scopes:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid sign-in step")
    return payload


bearer = HTTPBearer(auto_error=False)


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        payload = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if payload.get("scope"):        # a half-finished two-factor sign-in is not a session
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Two-factor sign-in not completed")
    user = db.get(User, payload.get("sub"))
    if not user or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")
    return user


def require(*roles: str) -> Callable[..., User]:
    """Dependency factory: require(\"analyst\", \"admin\") allows only those roles."""
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role: {', '.join(roles)}")
        return user
    return check
