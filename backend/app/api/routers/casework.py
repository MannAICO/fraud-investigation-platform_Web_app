"""Staff routes for follow-up information, re-runs, attachments and in-app notifications."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ...db.models import Attachment, Dispute, Notification, User
from ...db.session import get_db
from ...security.auth import current_user, require
from ...services import audit, investigations as svc, notifications
from .portal import submit_answers

router = APIRouter(prefix="/api")
DECIDER = require("analyst", "admin")
STAFF = require("analyst", "auditor", "admin")


@router.post("/disputes/{dispute_id}/answers")
async def staff_answer(dispute_id: str, background: BackgroundTasks, answers: str = Form("{}"),
                       files: list[UploadFile] = File(default=[]), file_items: str = Form("[]"),
                       db: Session = Depends(get_db), user: User = Depends(DECIDER)) -> dict:
    """Record information the customer gave by phone, email or in branch, on their behalf."""
    return await submit_answers(dispute_id, background, answers, files, file_items, db, user)


@router.post("/disputes/{dispute_id}/rerun")
def staff_rerun(dispute_id: str, background: BackgroundTasks, db: Session = Depends(get_db),
                user: User = Depends(DECIDER)) -> dict:
    try:
        inv_id = svc.rerun(dispute_id, user)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))
    except svc.Conflict as e:
        raise HTTPException(409, str(e))
    background.add_task(notifications.dispatch_queued)
    db.expire_all()
    return svc.detail(db, inv_id)


@router.get("/attachments/{att_id}")
def download(att_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    a = db.get(Attachment, att_id)
    if not a:
        raise HTTPException(404, "File not found")
    if user.role == "customer":
        d = db.get(Dispute, a.dispute_id)
        if d.customer_id != user.customer_id:
            raise HTTPException(404, "File not found")
    elif user.role not in ("analyst", "auditor", "admin"):
        raise HTTPException(403, "Not allowed")
    audit.record(db, user.id, "attachment.viewed", "attachment", a.id, {"dispute_id": a.dispute_id, "sha256": a.sha256})
    db.commit()
    # served as a download with a fixed type, never rendered inline as HTML
    return Response(a.data, media_type=a.content_type, headers={
        "Content-Disposition": f'attachment; filename="{a.filename}"', "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'", "Cache-Control": "private, no-store"})


# --- in-app notifications (staff and customers) ---------------------------------------------------
@router.get("/notifications")
def inbox(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    cond = notifications.inbox_filter(user)
    rows = db.execute(select(Notification).where(cond).order_by(Notification.id.desc()).limit(50)).scalars().all()
    unread = db.execute(select(func.count()).select_from(Notification).where(cond, Notification.read_at.is_(None))).scalar()
    return {"unread": unread, "items": [{"id": n.id, "subject": n.subject, "body": n.body, "link": n.link,
                                         "dispute_id": n.dispute_id, "read": n.read_at is not None,
                                         "at": n.created_at.isoformat()} for n in rows]}


@router.post("/notifications/read")
def mark_read(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict:
    db.execute(update(Notification).where(notifications.inbox_filter(user), Notification.read_at.is_(None))
               .values(read_at=datetime.now(timezone.utc).replace(tzinfo=None)))
    db.commit()
    return {"ok": True}
