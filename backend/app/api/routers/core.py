"""REST API routes. Roles: analyst (investigate and decide), auditor (read and audit), admin (everything)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...config import settings
from ...db.models import (AuditLog, Card, Customer, Dispute, EvalRun, Investigation, Merchant, MLModel,
                          PolicyChunk, Transaction, User)
from ...db.session import get_db
from ...security.auth import create_token, current_user, require
from ...services import accounts, audit, investigations as svc, mfa

router = APIRouter(prefix="/api")
ANY = require("analyst", "auditor", "admin")
DECIDER = require("analyst", "admin")
AUDITOR = require("auditor", "admin")


# --- auth -------------------------------------------------------------------------------------
class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> dict:
    """Step 1: password. If two-factor is on, returns {mfa_required, mfa_token} instead of a session; if the role
    requires two-factor and it isn't set up yet, returns {mfa_setup_required, mfa_token}."""
    try:
        user = accounts.authenticate(db, body.email, body.password)
    except accounts.AccountError as e:
        raise HTTPException(401, str(e))
    if user.mfa_enabled:
        db.commit()
        return {"mfa_required": True, "mfa_token": create_token(user, "mfa")}
    if mfa.required_for(user):
        db.commit()
        return {"mfa_setup_required": True, "mfa_token": create_token(user, "mfa_setup")}
    return finish_login(db, user)


def finish_login(db: Session, user: User, method: str = "password") -> dict:
    user.failed_logins, user.locked_until = 0, None
    audit.record(db, user.id, "user.login", "user", user.id, {"method": method})
    db.commit()
    return {"token": create_token(user), "user": _session_user(user)}


def _session_user(user: User) -> dict:
    return {"id": user.id, "name": user.name, "role": user.role, "customer_id": user.customer_id,
            "must_change_password": user.must_change_password, "mfa_enabled": user.mfa_enabled}


@router.get("/auth/me")
def me(user: User = Depends(current_user)) -> dict:
    return {**_session_user(user), "email": user.email}


@router.get("/config")
def public_config() -> dict:
    """Public settings the sign-in page needs. Demo accounts are only advertised in demo mode."""
    return {"demo_mode": settings.demo_mode, "llm_mode": settings.llm_mode,
            "mfa_required_roles": sorted(settings.mfa_required_roles),
            "virus_scan": "clamav" if settings.clamav_host and settings.upload_scan != "off" else "built-in",
            "max_upload_mb": settings.max_upload_mb,
            "email_enabled": bool(settings.smtp_host), "sms_enabled": bool(settings.twilio_sid)}


# --- customers and transactions ------------------------------------------------------------
def _mask_email(e: str) -> str:
    name, _, domain = e.partition("@")
    return f"{name[:2]}***@{domain}"


@router.get("/customers")
def customers(q: str = "", limit: int = Query(50, le=300), db: Session = Depends(get_db), _: User = Depends(ANY)) -> list[dict]:
    stmt = select(Customer, Card).join(Card, Card.customer_id == Customer.id).order_by(Customer.id).limit(limit)
    if q:
        stmt = stmt.where((Customer.full_name.ilike(f"%{q}%")) | (Customer.id.ilike(f"%{q}%")))
    return [{"id": c.id, "name": c.full_name, "email": _mask_email(c.email), "home_country": c.home_country,
             "card_last4": k.pan_last4, "card_status": k.status} for c, k in db.execute(stmt).all()]


@router.get("/customers/{customer_id}/transactions")
def transactions(customer_id: str, limit: int = Query(100, le=500), db: Session = Depends(get_db),
                 _: User = Depends(ANY)) -> list[dict]:
    if not db.get(Customer, customer_id):
        raise HTTPException(404, "Customer not found")
    rows = db.execute(select(Transaction, Merchant).join(Merchant, Merchant.id == Transaction.merchant_id)
                      .join(Card, Card.id == Transaction.card_id).where(Card.customer_id == customer_id)
                      .order_by(Transaction.ts.desc()).limit(limit)).all()
    return [{"id": t.id, "ts": t.ts.isoformat(sep=" "), "amount": float(t.amount), "currency": t.currency,
             "merchant": m.name, "category": m.category, "channel": t.channel, "country": t.country,
             "is_recurring": t.is_recurring, "age_days": (settings.as_of - t.ts).days} for t, m in rows]


# --- disputes and investigations -------------------------------------------------------------
class DisputeIn(BaseModel):
    customer_id: str
    transaction_id: str
    complaint: str = Field(min_length=10, max_length=3000)


@router.post("/disputes")
def create_dispute(body: DisputeIn, db: Session = Depends(get_db), user: User = Depends(DECIDER)) -> dict:
    try:
        inv_id = svc.open_dispute(body.customer_id, body.transaction_id, body.complaint, user)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))
    return svc.detail(db, inv_id)


@router.get("/disputes")
def list_disputes(status: Optional[str] = None, limit: int = Query(100, le=500), db: Session = Depends(get_db),
                  _: User = Depends(ANY)) -> list[dict]:
    """One row per dispute, showing its latest investigation run."""
    latest = (select(Investigation.dispute_id, func.max(Investigation.run_number).label("rn"))
              .group_by(Investigation.dispute_id).subquery())
    stmt = (select(Dispute, Investigation).join(Investigation, Investigation.dispute_id == Dispute.id)
            .join(latest, (latest.c.dispute_id == Investigation.dispute_id) & (latest.c.rn == Investigation.run_number))
            .order_by(Dispute.created_at.desc()).limit(limit))
    portal_users = set(db.execute(select(User.id).where(User.role == "customer")).scalars())
    if status == "awaiting_customer":
        stmt = stmt.where(Dispute.status == "awaiting_customer")
    elif status:
        stmt = stmt.where(Investigation.status == status)
    return [{"dispute_id": d.id, "investigation_id": i.id, "customer_id": d.customer_id, "transaction_id": d.transaction_id,
             "reason": i.reason, "recommendation": i.recommendation, "fraud_score": i.fraud_score, "status": i.status,
             "dispute_status": d.status, "run_number": i.run_number, "channel": "portal" if d.created_by in portal_users else "staff",
             "final_outcome": i.final_outcome, "priority": d.priority, "sla_due_at": d.sla_due_at.isoformat(),
             "created_at": d.created_at.isoformat()} for d, i in db.execute(stmt).all()]


@router.get("/investigations/{inv_id}")
def get_investigation(inv_id: str, db: Session = Depends(get_db), _: User = Depends(ANY)) -> dict:
    try:
        return svc.detail(db, inv_id)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))


@router.get("/investigations/{inv_id}/report.md", response_class=PlainTextResponse)
def report_md(inv_id: str, db: Session = Depends(get_db), _: User = Depends(ANY)) -> str:
    d = get_investigation(inv_id, db)
    if not d["report"]:
        raise HTTPException(404, "No report yet")
    return d["report"]["content_md"]


class DecisionIn(BaseModel):
    approve: bool
    final_outcome: Optional[str] = None
    note: Optional[str] = Field(None, max_length=1000)


@router.post("/investigations/{inv_id}/decision")
def decide(inv_id: str, body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(DECIDER)) -> dict:
    try:
        svc.decide(inv_id, user, body.approve, body.final_outcome, body.note)
    except svc.NotFound as e:
        raise HTTPException(404, str(e))
    except svc.Conflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.expire_all()
    return svc.detail(db, inv_id)


# --- audit, metrics, policies ----------------------------------------------------------------
@router.get("/audit")
def audit_log(entity_id: Optional[str] = None, limit: int = Query(200, le=1000), db: Session = Depends(get_db),
              _: User = Depends(AUDITOR)) -> list[dict]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    return [{"id": a.id, "at": a.at.isoformat(sep=" "), "actor": a.actor, "action": a.action, "entity": a.entity,
             "entity_id": a.entity_id, "details": a.details, "hash": a.hash, "prev_hash": a.prev_hash}
            for a in db.execute(stmt).scalars()]


@router.get("/audit/verify")
def audit_verify(db: Session = Depends(get_db), _: User = Depends(AUDITOR)) -> dict:
    return audit.verify_chain(db)


@router.get("/metrics")
def metrics(db: Session = Depends(get_db), _: User = Depends(ANY)) -> dict:
    model = db.execute(select(MLModel).where(MLModel.is_active.is_(True))).scalar_one_or_none()
    runs = db.execute(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(20)).scalars().all()
    latest = {}
    for r in runs:
        latest.setdefault(r.set_name, {"set": r.set_name, "mode": r.mode, "metrics": r.metrics, "at": r.created_at.isoformat()})
    counts = dict(db.execute(select(Investigation.status, func.count()).where(Investigation.status != "superseded")
                             .group_by(Investigation.status)).all())
    return {"model": None if not model else {"version": model.version, "algorithm": model.algorithm,
                                              "threshold": model.threshold, "metrics": model.metrics},
            "evals": list(latest.values()), "investigations": counts, "llm_mode": settings.llm_mode}


@router.get("/policies")
def policies(db: Session = Depends(get_db), _: User = Depends(ANY)) -> list[dict]:
    return [{"section_id": p.section_id, "title": p.title, "text": p.text, "doc": p.doc}
            for p in db.execute(select(PolicyChunk).order_by(PolicyChunk.id)).scalars()]


@router.get("/examples")
def examples(db: Session = Depends(get_db), _: User = Depends(ANY)) -> list[dict]:
    """Ready-made demo scenarios picked from the synthetic data."""
    from datetime import timedelta
    from sqlalchemy import and_
    from sqlalchemy.orm import aliased

    recent = settings.as_of - timedelta(days=40)
    out = []

    def first(stmt):
        return db.execute(stmt.limit(1)).first()

    def base():
        return select(Transaction.id, Card.customer_id).join(Card, Card.id == Transaction.card_id)

    for pattern, label, text in [
        ("card_testing", "Card testing fraud", "I don't recognise this payment. I still have my card with me."),
        ("account_takeover", "Account takeover", "Someone has used my card online, this wasn't me."),
        ("stolen_card_pos", "Stolen card abroad", "My wallet was stolen and there are payments I didn't make."),
        ("cnp_stealth", "Quiet online fraud", "I never made this purchase."),
    ]:
        r = first(base().where(Transaction.fraud_pattern == pattern, Transaction.ts >= recent, Transaction.amount > 20)
                  .order_by(Transaction.amount.desc(), Transaction.id))
        if r:
            out.append({"label": label, "transaction_id": r[0], "customer_id": r[1], "complaint": text})
    t2 = aliased(Transaction)
    r = first(base().join(t2, and_(t2.card_id == Transaction.card_id, t2.merchant_id == Transaction.merchant_id,
                                   t2.amount == Transaction.amount, t2.id != Transaction.id,
                                   t2.ts.between(Transaction.ts - timedelta(hours=48), Transaction.ts)))
              .where(Transaction.ts >= settings.as_of - timedelta(days=100), Transaction.is_recurring.is_(False))
              .order_by(Transaction.id))
    if r:
        out.append({"label": "Duplicate charge", "transaction_id": r[0], "customer_id": r[1],
                    "complaint": "I was charged twice for the same purchase."})
    r = first(base().where(Transaction.is_recurring.is_(True), Transaction.ts >= recent).order_by(Transaction.id))
    if r:
        out.append({"label": "Charged after cancelling", "transaction_id": r[0], "customer_id": r[1],
                    "complaint": "I cancelled this subscription on 2 November and have the confirmation email, but I was still charged."})
    t3 = aliased(Transaction)
    earlier_here = (select(t3.id).where(t3.card_id == Transaction.card_id, t3.merchant_id == Transaction.merchant_id,
                                        t3.id != Transaction.id, t3.ts.between(Transaction.ts - timedelta(days=90), Transaction.ts))
                    .exists())
    r = first(base().where(Transaction.is_fraud.is_(False), Transaction.channel == "pos", Transaction.ts >= recent,
                           Transaction.amount > 30, ~earlier_here).order_by(Transaction.id))
    if r:
        out.append({"label": "Forgotten purchase", "transaction_id": r[0], "customer_id": r[1],
                    "complaint": "I don't recognise this charge."})
    r = first(base().where(Transaction.ts < settings.as_of - timedelta(days=130), Transaction.amount > 30).order_by(Transaction.id))
    if r:
        out.append({"label": "Too late to dispute", "transaction_id": r[0], "customer_id": r[1],
                    "complaint": "I never made this payment."})
    return out
