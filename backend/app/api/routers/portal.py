"""Customer portal: customers sign in, see their own transactions, raise disputes, answer requests for
information and upload files. Every query is scoped to the signed-in customer's id."""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db.models import Card, Customer, Dispute, Merchant, Transaction, User
from ...db.session import get_db
from ...security.auth import require
from ...services import attachments, investigations as svc, notifications
from ...agents.followup import InvalidAnswer

router = APIRouter(prefix="/api/portal")
CUSTOMER = require("customer")
MAX_FILES = 5


@router.get("/me")
def me(db: Session = Depends(get_db), user: User = Depends(CUSTOMER)) -> dict:
    c = db.get(Customer, user.customer_id)
    cards = db.execute(select(Card).where(Card.customer_id == c.id)).scalars().all()
    return {"name": c.full_name, "customer_id": c.id, "email": user.email,
            "cards": [{"last4": k.pan_last4, "status": k.status} for k in cards]}


@router.get("/transactions")
def my_transactions(limit: int = Query(60, le=300), db: Session = Depends(get_db), user: User = Depends(CUSTOMER)) -> list[dict]:
    disputed = set(db.execute(select(Dispute.transaction_id).where(Dispute.customer_id == user.customer_id)).scalars())
    rows = db.execute(select(Transaction, Merchant).join(Merchant, Merchant.id == Transaction.merchant_id)
                      .join(Card, Card.id == Transaction.card_id).where(Card.customer_id == user.customer_id,
                                                                       Transaction.ts <= settings.as_of)
                      .order_by(Transaction.ts.desc()).limit(limit)).all()
    return [{"id": t.id, "date": t.ts.strftime("%Y-%m-%d %H:%M"), "amount": float(t.amount), "currency": t.currency,
             "merchant": m.name, "category": m.category, "channel": t.channel, "country": t.country,
             "disputed": t.id in disputed, "can_dispute": (settings.as_of - t.ts) <= timedelta(days=120)} for t, m in rows]


class NewDisputeIn(BaseModel):
    transaction_id: str = Field(max_length=20)
    complaint: str = Field(min_length=10, max_length=3000)


@router.post("/disputes")
def new_dispute(body: NewDisputeIn, background: BackgroundTasks, db: Session = Depends(get_db),
                user: User = Depends(CUSTOMER)) -> dict:
    owned = db.execute(select(Transaction.id).join(Card, Card.id == Transaction.card_id)
                       .where(Transaction.id == body.transaction_id, Card.customer_id == user.customer_id)).scalar_one_or_none()
    if not owned:
        raise HTTPException(404, "Transaction not found on your account")
    existing = db.execute(select(Dispute.id).where(Dispute.transaction_id == body.transaction_id,
                                                   Dispute.customer_id == user.customer_id,
                                                   Dispute.status != "closed")).scalar_one_or_none()
    if existing:
        raise HTTPException(409, f"You already have an open dispute ({existing}) for this transaction")
    inv_id = svc.open_dispute(user.customer_id, body.transaction_id, body.complaint, user)
    background.add_task(notifications.dispatch_queued)
    db.expire_all()
    return svc.portal_detail(db, svc.detail(db, inv_id)["dispute_id"], user)


@router.get("/disputes")
def my_disputes(db: Session = Depends(get_db), user: User = Depends(CUSTOMER)) -> list[dict]:
    rows = db.execute(select(Dispute).where(Dispute.customer_id == user.customer_id)
                      .order_by(Dispute.created_at.desc())).scalars().all()
    return [svc.portal_summary(db, d) for d in rows]


@router.get("/disputes/{dispute_id}")
def my_dispute(dispute_id: str, db: Session = Depends(get_db), user: User = Depends(CUSTOMER)) -> dict:
    try:
        return svc.portal_detail(db, dispute_id, user)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))


@router.post("/disputes/{dispute_id}/answers")
async def answer(dispute_id: str, background: BackgroundTasks, answers: str = Form("{}"),
                 files: list[UploadFile] = File(default=[]), file_items: str = Form("[]"),
                 db: Session = Depends(get_db), user: User = Depends(CUSTOMER)) -> dict:
    """multipart form: answers = JSON {item: {value, note}}, files = uploads, file_items = JSON list giving the
    missing item each file belongs to (same order as files)."""
    return await submit_answers(dispute_id, background, answers, files, file_items, db, user)


async def submit_answers(dispute_id, background, answers, files, file_items, db, user) -> dict:
    try:
        parsed = json.loads(answers or "{}")
        items = json.loads(file_items or "[]")
        assert isinstance(parsed, dict) and isinstance(items, list)
    except Exception:
        raise HTTPException(422, "Malformed form data")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"At most {MAX_FILES} files at a time")
    if len(items) != len(files):
        raise HTTPException(422, "Each file needs the item it belongs to")
    by_item: dict[str, list[tuple[str, bytes]]] = {}
    limit = int(settings.max_upload_mb * 1024 * 1024)
    for f, item in zip(files, items):
        data = await f.read(limit + 1)
        by_item.setdefault(str(item), []).append((f.filename or "file", data))
    try:
        result = svc.answer_items(dispute_id, user, parsed, by_item)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))
    except svc.Conflict as e:
        raise HTTPException(409, str(e))
    except (InvalidAnswer, attachments.Rejected, ValueError) as e:
        raise HTTPException(422, str(e))
    background.add_task(notifications.dispatch_queued)
    db.expire_all()
    return result
