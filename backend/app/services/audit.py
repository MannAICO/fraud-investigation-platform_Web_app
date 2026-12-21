"""Tamper-evident audit trail.

Each row stores the hash of the row before it, so changing or deleting any past row breaks the
chain, and verify_chain() finds it. On top of that, a database trigger rejects UPDATE and DELETE.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db.models import AuditLog

GENESIS = "0" * 64
LOCK_ID = 424242   # advisory lock so two requests can't both chain onto the same previous row


def _row_hash(prev_hash: str, at: datetime, actor: str, action: str, entity: str, entity_id: str, details: dict) -> str:
    body = json.dumps({"prev": prev_hash, "at": at.isoformat(), "actor": actor, "action": action,
                       "entity": entity, "entity_id": entity_id, "details": details},
                      sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def record(db: Session, actor: str, action: str, entity: str, entity_id: str, details: dict[str, Any] | None = None) -> AuditLog:
    """Append an audit entry. Call inside the same transaction as the change it describes."""
    details = json.loads(json.dumps(details or {}, default=str))
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_ID})
    last = db.execute(select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1)).scalar()
    prev = last or GENESIS
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    row = AuditLog(at=at, actor=actor, action=action, entity=entity, entity_id=entity_id, details=details,
                   prev_hash=prev, hash=_row_hash(prev, at, actor, action, entity, entity_id, details))
    db.add(row)
    db.flush()
    return row


def verify_chain(db: Session) -> dict[str, Any]:
    prev = GENESIS
    n = 0
    for row in db.execute(select(AuditLog).order_by(AuditLog.id)).scalars():
        expected = _row_hash(prev, row.at, row.actor, row.action, row.entity, row.entity_id, row.details)
        if row.prev_hash != prev or row.hash != expected:
            return {"valid": False, "checked": n, "broken_at": row.id}
        prev = row.hash
        n += 1
    return {"valid": True, "checked": n, "broken_at": None}
