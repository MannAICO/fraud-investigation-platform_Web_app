"""Personal access keys for AI assistants (MCP). The key is shown once; only its SHA-256 hash is stored."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import McpKey, User
from . import audit

PREFIX = "fipk_"
MAX_ACTIVE = 5
STAFF = ("analyst", "auditor", "admin")


class KeyError_(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def public(k: McpKey) -> dict:
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "created_at": k.created_at.isoformat(),
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "revoked": k.revoked_at is not None}


def create(db: Session, user: User, name: str) -> tuple[McpKey, str]:
    if user.role not in STAFF:
        raise KeyError_("Only staff can create AI assistant keys")
    name = (name or "").strip()[:60] or "AI assistant"
    active = db.execute(select(func.count()).select_from(McpKey)
                        .where(McpKey.user_id == user.id, McpKey.revoked_at.is_(None))).scalar_one()
    if active >= MAX_ACTIVE:
        raise KeyError_(f"You already have {MAX_ACTIVE} active keys. Revoke one first.")
    key = PREFIX + secrets.token_urlsafe(32)
    k = McpKey(user_id=user.id, name=name, prefix=key[:12], key_hash=_hash(key), created_at=_now())
    db.add(k)
    db.flush()
    audit.record(db, user.id, "mcp.key_created", "mcp_key", str(k.id), {"name": name, "prefix": k.prefix})
    return k, key


def revoke(db: Session, user: User, key_id: int) -> McpKey:
    k = db.get(McpKey, key_id)
    if not k or (k.user_id != user.id and user.role != "admin"):
        raise KeyError_("Key not found")
    if k.revoked_at is None:
        k.revoked_at = _now()
        audit.record(db, user.id, "mcp.key_revoked", "mcp_key", str(k.id), {"name": k.name, "prefix": k.prefix})
    return k


def resolve(db: Session, key: str) -> tuple[McpKey, User] | None:
    """The key's owner, if the key is valid, not revoked, and the owner is an active staff member."""
    if not key or not key.startswith(PREFIX):
        return None
    k = db.execute(select(McpKey).where(McpKey.key_hash == _hash(key))).scalar_one_or_none()
    if not k or k.revoked_at is not None:
        return None
    user = db.get(User, k.user_id)
    if not user or not user.active or user.role not in STAFF:
        return None
    k.last_used_at = _now()
    return k, user
