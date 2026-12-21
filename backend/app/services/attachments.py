"""Customer file uploads: receipts, statements, cancellation emails.

Checks: size limit (MAX_UPLOAD_MB), type by file signature (PDF, PNG, JPEG, plain text), safe file name.
The SHA-256 of every file is stored and shown, so later tampering can be detected (policy ATT-1).
The AI does not read the files; an analyst reviews them (ATT-1.3).
"""

from __future__ import annotations

import hashlib
import re
import uuid

from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import Attachment
from . import scanner

SIGNATURES = [(b"%PDF-", "application/pdf", ".pdf"), (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
              (b"\xff\xd8\xff", "image/jpeg", ".jpg")]


class Rejected(ValueError):
    pass


def sniff(data: bytes, filename: str) -> str:
    for magic, ctype, _ in SIGNATURES:
        if data.startswith(magic):
            return ctype
    if filename.lower().endswith((".txt", ".eml")):
        try:
            data.decode("utf-8")
            if b"\x00" not in data:
                return "text/plain"
        except UnicodeDecodeError:
            pass
    raise Rejected("Only PDF, PNG, JPEG or plain-text files are accepted")


def safe_name(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" .") or "file"
    return name[:120]


def save(db: Session, dispute_id: str, filename: str, data: bytes, uploaded_by: str, missing_item: str | None) -> Attachment:
    if not data:
        raise Rejected("The file is empty")
    limit = int(settings.max_upload_mb * 1024 * 1024)
    if len(data) > limit:
        raise Rejected(f"Files must be {settings.max_upload_mb:g} MB or smaller")
    ctype = sniff(data, filename)
    try:
        result = scanner.scan(data, ctype)
    except scanner.Infected as exc:
        raise Rejected(str(exc))
    except scanner.ScannerUnavailable:
        raise Rejected("Files can't be checked for viruses right now. Please try again in a few minutes.")
    att = Attachment(scan_status=result.status, scan_engine=result.engine,id="ATT-" + uuid.uuid4().hex[:10].upper(), dispute_id=dispute_id, missing_item=missing_item,
                     filename=safe_name(filename), content_type=ctype, size=len(data),
                     sha256=hashlib.sha256(data).hexdigest(), data=data, uploaded_by=uploaded_by)
    db.add(att)
    db.flush()
    return att


def public(a: Attachment) -> dict:
    return {"id": a.id, "filename": a.filename, "content_type": a.content_type, "size": a.size, "sha256": a.sha256,
            "missing_item": a.missing_item, "scan_status": a.scan_status, "scan_engine": a.scan_engine, "uploaded_by": a.uploaded_by, "created_at": a.created_at.isoformat()
            if a.created_at else None}
