"""Evidence store: every piece of evidence gets an id, a source and a SHA-256 hash (policy EVR-1)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import Evidence


def content_hash(content: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()


def add(db: Session, investigation_id: str, type_: str, title: str, source_ref: str, content: dict[str, Any]) -> dict:
    content = json.loads(json.dumps(content, default=str))
    n = db.execute(select(func.count()).select_from(Evidence).where(Evidence.investigation_id == investigation_id)).scalar()
    ev = Evidence(id=f"{investigation_id}-E{n + 1}", investigation_id=investigation_id, type=type_, title=title,
                  source_ref=source_ref, content=content, content_hash=content_hash(content))
    db.add(ev)
    db.flush()
    return {"id": ev.id, "label": label(ev.id), "type": type_, "title": title, "source_ref": source_ref,
            "content": content, "hash": ev.content_hash}


def label(evidence_id: str) -> str:
    """Short label used in reports: INV-1A2B3C4D-E3 -> E3."""
    return evidence_id.rsplit("-", 1)[-1]


def verify(ev: Evidence) -> bool:
    return content_hash(ev.content) == ev.content_hash
