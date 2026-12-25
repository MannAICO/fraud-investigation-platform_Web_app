"""Investigation workflow: open a dispute, run the agent, record the analyst's decision."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import followup
from ..agents.graph import assert_masked, get_graph
from ..config import settings
from ..db.models import (AiSuggestion, Approval, Attachment, Card, Customer, Dispute, Evidence, Investigation, McpKey,
                         MissingInfo, Report, Transaction, User)
from ..db.session import session_scope
from ..security.pii import mask_pii
from . import attachments as att_svc, audit, notifications as notify
from .evidence import label, verify

OUTCOMES = ["FRAUD_CONFIRMED", "REFUND", "MERCHANT_DISPUTE", "REQUEST_INFO", "DECLINE"]


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def open_dispute(customer_id: str, transaction_id: str, complaint: str, user: User) -> str:
    """Mask the complaint, save the dispute, run the investigation. Returns the investigation id."""
    if user.role == "customer" and user.customer_id != customer_id:
        raise NotFound("Customer not found")
    with session_scope() as db:
        cust = db.get(Customer, customer_id)
        if not cust:
            raise NotFound("Customer not found")
        masked, found = mask_pii(complaint, [cust.full_name])
        assert_masked(masked, [cust.full_name])
        del complaint   # the raw text goes no further
        dispute_id = "DSP-" + uuid.uuid4().hex[:8].upper()
        inv_id = "INV-" + uuid.uuid4().hex[:8].upper()
        db.add(Dispute(id=dispute_id, customer_id=customer_id, transaction_id=transaction_id, complaint_masked=masked,
                       status="open", created_at=_now(), sla_due_at=_now() + timedelta(days=10),   # DP-6.2
                       created_by=user.id))
        db.flush()
        db.add(Investigation(id=inv_id, dispute_id=dispute_id, thread_id=inv_id, llm_mode=settings.llm_mode))
        audit.record(db, user.id, "dispute.created", "dispute", dispute_id,
                     {"transaction_id": transaction_id, "pii_masked": found,
                      "channel": "customer_portal" if user.role == "customer" else "staff"})
    _run(inv_id, dispute_id, customer_id, transaction_id, masked, {})
    with session_scope() as db:
        d = db.get(Dispute, dispute_id)
        notify.to_customer(db, customer_id, f"We received your dispute {dispute_id}",
                           f"Thank you. We are investigating transaction {transaction_id}. We aim to reply by "
                           f"{d.sla_due_at:%d %b %Y}. You can follow progress in the disputes portal.",
                           dispute_id, f"/portal/disputes/{dispute_id}")
        if user.role == "customer":
            notify.to_role(db, "analyst", f"New dispute {dispute_id} from the customer portal",
                           f"Customer {customer_id} disputed {transaction_id}. The investigation is ready for review.",
                           dispute_id, f"/cases/{inv_id}")
    return inv_id


def _run(inv_id: str, dispute_id: str, customer_id: str, transaction_id: str, masked: str, supplied: dict) -> None:
    """Run the agent graph until it pauses for human approval, then store the result."""
    config = {"configurable": {"thread_id": inv_id}}
    graph = get_graph()
    graph.invoke({"investigation_id": inv_id, "dispute_id": dispute_id, "customer_id": customer_id,
                  "transaction_id": transaction_id, "complaint_masked": masked, "supplied": supplied,
                  "evidence": {}, "trace": []}, config)
    st = graph.get_state(config).values

    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        ml, out, facts = st.get("ml") or {}, st["outcome"], st["facts"]
        inv.reason, inv.reason_confidence = facts["reason"], facts["confidence"]
        inv.fraud_score = ml.get("probability") if ml.get("available") else None
        inv.model_version = ml.get("model_version")
        inv.signals = [f["pattern"] for f in (st.get("patterns") or {}).get("findings", [])]
        inv.recommendation, inv.policy_section, inv.explanation = out["recommendation"], out["policy_section"], out["explanation"]
        inv.trace, inv.status = st["trace"], "pending_approval"
        d = db.get(Dispute, dispute_id)
        d.reason, d.status = facts["reason"], "pending_approval"
        d.priority = "high" if facts["reason"] == "unrecognized_transaction" else "normal"
        if d.priority == "high":
            d.sla_due_at = min(d.sla_due_at, d.created_at + timedelta(days=2))   # DP-6.1
        audit.record(db, "agent", "investigation.recommended", "investigation", inv_id,
                     {"recommendation": out["recommendation"], "policy": out["policy_section"], "run": inv.run_number,
                      "fraud_score": inv.fraud_score, "grounding": st["report"]["grounding"]["grounding_score"]})


def latest_run(db: Session, dispute_id: str) -> Investigation:
    inv = db.execute(select(Investigation).where(Investigation.dispute_id == dispute_id)
                     .order_by(Investigation.run_number.desc()).limit(1)).scalar_one_or_none()
    if not inv:
        raise NotFound("Dispute not found")
    return inv


def open_items(db: Session, dispute_id: str) -> list[MissingInfo]:
    inv = latest_run(db, dispute_id)
    return db.execute(select(MissingInfo).where(MissingInfo.investigation_id == inv.id).order_by(MissingInfo.id)).scalars().all()


def answer_items(dispute_id: str, user: User, answers: dict[str, dict], files: dict[str, list[tuple[str, bytes]]]) -> dict:
    """Store the customer's (or an analyst's, on the customer's behalf) answers and files.
    Re-runs the investigation automatically when every requested item has been answered."""
    try:
        return _answer_items(dispute_id, user, answers, files)
    except att_svc.Rejected as exc:
        if getattr(exc, "upload", None):
            _audit_rejected(dispute_id, user.id, *exc.upload, str(exc))
        raise


def _answer_items(dispute_id: str, user: User, answers: dict[str, dict], files: dict[str, list[tuple[str, bytes]]]) -> dict:
    with session_scope() as db:
        d = db.get(Dispute, dispute_id)
        if not d or (user.role == "customer" and d.customer_id != user.customer_id):
            raise NotFound("Dispute not found")
        if d.status == "closed":
            raise Conflict("This dispute is closed")
        cust = db.get(Customer, d.customer_id)
        rows = {m.item: m for m in open_items(db, dispute_id)}
        if not rows:
            raise Conflict("No information is currently requested for this dispute")
        saved = []
        for item in set(answers) | set(files):
            m = rows.get(item)
            if m is None:
                raise ValueError(f"{item} was not requested")
            if m.status == "received":
                continue
            if item == "transaction_details":
                tid = str(answers.get(item, {}).get("value", "")).strip().upper()
                owned = db.execute(select(Transaction.id).join(Card, Card.id == Transaction.card_id)
                                   .where(Transaction.id == tid, Card.customer_id == d.customer_id)).scalar_one_or_none()
                if not owned:
                    raise ValueError("That transaction is not on this customer's account")
            new_files = []
            for name, data in files.get(item, []):
                try:
                    new_files.append(att_svc.save(db, dispute_id, name, data, user.id, item))
                except att_svc.Rejected as exc:
                    exc.upload = (name, data)          # audited after this transaction rolls back
                    raise
            a = answers.get(item, {})
            value, note = a.get("value"), a.get("note")
            if isinstance(value, str) and followup.FORMS[item]["kind"] == "text":
                value = mask_pii(value, [cust.full_name])[0]
            if note:
                note = mask_pii(note, [cust.full_name])[0]
            prior = db.execute(select(Attachment.id).where(Attachment.dispute_id == dispute_id,
                                                           Attachment.missing_item == item)).scalars().all()
            resp = followup.validate(item, value, note, bool(prior))
            resp["attachment_ids"] = list(prior)
            m.response, m.status, m.answered_by, m.answered_at = resp, "received", user.id, _now()
            saved.append(item)
            audit.record(db, user.id, "missing_info.received", "dispute", dispute_id,
                         {"item": item, "files": [{"id": f.id, "sha256": f.sha256} for f in new_files]})
        remaining = [k for k, m in rows.items() if m.status != "received"]
    rerun_id = None
    if saved and not remaining:
        rerun_id = rerun(dispute_id, user, auto=True)
    return {"saved": saved, "remaining": remaining, "rerun_investigation_id": rerun_id}


def rerun(dispute_id: str, user: User, auto: bool = False) -> str:
    """Run the investigation again with every answer received so far (DP-7.2). The previous run, if still
    waiting for approval, is marked superseded. Returns the new investigation id."""
    with session_scope() as db:
        d = db.get(Dispute, dispute_id)
        if not d:
            raise NotFound("Dispute not found")
        if d.status == "closed":
            raise Conflict("This dispute is closed")
        prev = latest_run(db, dispute_id)
        if prev.status == "running":
            raise Conflict("An investigation run is already in progress")
        all_runs = db.execute(select(Investigation.id).where(Investigation.dispute_id == dispute_id)).scalars().all()
        answered = db.execute(select(MissingInfo).where(MissingInfo.investigation_id.in_(all_runs),
                                                        MissingInfo.status == "received").order_by(MissingInfo.id)).scalars().all()
        if not answered:
            raise Conflict("No follow-up information has been received yet")
        supplied: dict[str, dict] = {}
        for m in answered:                       # later answers replace earlier ones
            files = db.execute(select(Attachment).where(Attachment.id.in_(m.response.get("attachment_ids", [])))).scalars().all()
            supplied[m.item] = {"value": m.response.get("value"), "note": m.response.get("note"),
                                "attachments": [{"filename": f.filename, "sha256": f.sha256} for f in files],
                                "answered_by": "customer" if db.get(User, m.answered_by).role == "customer" else "analyst"}
        masked = d.complaint_masked
        if "dispute_description" in supplied:
            masked = f"{masked}\nMore detail from the customer: {supplied['dispute_description']['value']}"
        if "transaction_details" in supplied:
            new_txn = supplied["transaction_details"]["value"]
            if new_txn != d.transaction_id:
                audit.record(db, user.id, "dispute.transaction_corrected", "dispute", dispute_id,
                             {"from": d.transaction_id, "to": new_txn})
                d.transaction_id = new_txn
        if prev.status == "pending_approval":
            prev.status = "superseded"
            audit.record(db, user.id, "investigation.superseded", "investigation", prev.id, {"reason": "follow-up received"})
        inv_id = "INV-" + uuid.uuid4().hex[:8].upper()
        db.add(Investigation(id=inv_id, dispute_id=dispute_id, thread_id=inv_id, llm_mode=settings.llm_mode,
                             run_number=prev.run_number + 1, supplied=supplied))
        d.status = "open"
        audit.record(db, user.id, "investigation.rerun", "dispute", dispute_id,
                     {"run": prev.run_number + 1, "items": list(supplied), "auto": auto})
        customer_id, txn_id = d.customer_id, d.transaction_id
    _run(inv_id, dispute_id, customer_id, txn_id, masked, supplied)
    with session_scope() as db:
        notify.to_role(db, "analyst", f"Follow-up received on {dispute_id}",
                       f"New information was added and the investigation was run again (run "
                       f"{db.get(Investigation, inv_id).run_number}). It is waiting for approval.",
                       dispute_id, f"/cases/{inv_id}")
    return inv_id


def decide(investigation_id: str, user: User, approve: bool, final_outcome: Optional[str], note: Optional[str]) -> None:
    with session_scope() as db:
        inv = db.get(Investigation, investigation_id)
        if not inv:
            raise NotFound("Investigation not found")
        if inv.status != "pending_approval":
            raise Conflict(f"Investigation is already {inv.status}")
        if inv.id != latest_run(db, inv.dispute_id).id:
            raise Conflict("A newer investigation run exists for this dispute")
    if not approve and final_outcome not in OUTCOMES:
        raise ValueError(f"When rejecting, final_outcome must be one of {OUTCOMES}")
    config = {"configurable": {"thread_id": investigation_id}}
    get_graph().invoke(Command(resume={"approve": approve, "final_outcome": final_outcome, "note": note,
                                       "reviewer_id": user.id, "reviewer_name": user.name}), config)
    st = get_graph().get_state(config).values
    with session_scope() as db:
        inv = db.get(Investigation, investigation_id)
        inv.trace = st["trace"]
        _notify_outcome(db, inv)


CUSTOMER_TEXT = {
    "FRAUD_CONFIRMED": "We confirmed that the payment was fraudulent. Your card ending {last4} has been blocked to "
                       "protect you and the money will be credited back to your account. A replacement card is on its way.",
    "REFUND": "We confirmed the problem and the amount will be refunded to your account within 5 business days.",
    "MERCHANT_DISPUTE": "We have raised a formal dispute with the merchant. They must respond within the card scheme's "
                        "deadlines, and we will let you know the result.",
    "DECLINE": "After reviewing your dispute, we are unable to take further action on this transaction. {why}",
}


def _notify_outcome(db: Session, inv: Investigation) -> None:
    d = db.get(Dispute, inv.dispute_id)
    link = f"/portal/disputes/{d.id}"
    if inv.final_outcome == "REQUEST_INFO" or d.status == "awaiting_customer":
        items = db.execute(select(MissingInfo).where(MissingInfo.investigation_id == inv.id)).scalars().all()
        lines = "\n".join(f"- {followup.FORMS.get(m.item, {}).get('label', m.reason)}" for m in items) or \
            "- More details about the transaction"
        notify.to_customer(db, d.customer_id, f"We need more information about dispute {d.id}",
                           f"To continue your dispute we need:\n{lines}\n\nPlease reply in the disputes portal.",
                           d.id, link, sms=f"Your bank: we need more information for dispute {d.id}. Please check the disputes portal.")
        return
    card = db.execute(select(Card).join(Transaction, Transaction.card_id == Card.id)
                      .where(Transaction.id == d.transaction_id)).scalar_one_or_none()
    why = inv.explanation if inv.final_outcome == inv.recommendation else ""
    body = CUSTOMER_TEXT.get(inv.final_outcome, "Your dispute has been decided.").format(
        last4=card.pan_last4 if card else "****", why=why)
    sms = (f"Your bank: fraud confirmed on dispute {d.id}. Card ending {card.pan_last4 if card else '****'} is blocked. "
           f"Never share your PIN or one-time codes.") if inv.final_outcome == "FRAUD_CONFIRMED" else None
    notify.to_customer(db, d.customer_id, f"Update on your dispute {d.id}", body, d.id, link, sms=sms)


def detail(db: Session, investigation_id: str) -> dict[str, Any]:
    inv = db.get(Investigation, investigation_id)
    if not inv:
        raise NotFound("Investigation not found")
    d = db.get(Dispute, inv.dispute_id)
    evs = db.execute(select(Evidence).where(Evidence.investigation_id == inv.id)).scalars().all()
    rep = db.execute(select(Report).where(Report.investigation_id == inv.id)).scalar_one_or_none()
    missing = db.execute(select(MissingInfo).where(MissingInfo.investigation_id == inv.id)).scalars().all()
    appr = db.execute(select(Approval, User).join(User, User.id == Approval.reviewer_id)
                      .where(Approval.investigation_id == inv.id)).first()
    # live card status (the evidence keeps the status as it was during the investigation)
    card_now = db.execute(select(Card.status).join(Transaction, Transaction.card_id == Card.id)
                          .where(Transaction.id == d.transaction_id)).scalar_one_or_none()
    return {
        "card_status_now": card_now,
        "investigation_id": inv.id, "dispute_id": d.id, "customer_id": d.customer_id, "transaction_id": d.transaction_id,
        "complaint_masked": d.complaint_masked, "priority": d.priority, "sla_due_at": d.sla_due_at.isoformat(),
        "status": inv.status, "reason": inv.reason, "reason_confidence": inv.reason_confidence,
        "fraud_score": inv.fraud_score, "model_version": inv.model_version, "signals": inv.signals,
        "recommendation": inv.recommendation, "policy_section": inv.policy_section, "explanation": inv.explanation,
        "final_outcome": inv.final_outcome, "llm_mode": inv.llm_mode, "trace": inv.trace,
        "started_at": inv.started_at.isoformat() if inv.started_at else None,
        "completed_at": inv.completed_at.isoformat() if inv.completed_at else None,
        "evidence": sorted([{"id": e.id, "label": label(e.id), "type": e.type, "title": e.title, "source_ref": e.source_ref,
                             "content": e.content, "hash": e.content_hash, "intact": verify(e)} for e in evs],
                           key=lambda e: int(e["label"][1:])),
        "missing_info": [{"id": m.id, "item": m.item, "reason": m.reason, "policy": m.policy, "status": m.status,
                          "response": _safe_response(m), "answered_at": m.answered_at.isoformat() if m.answered_at else None,
                          "form": followup.FORMS.get(m.item)} for m in missing],
        "dispute_status": d.status, "run_number": inv.run_number, "supplied": inv.supplied,
        "runs": [{"investigation_id": r.id, "run_number": r.run_number, "status": r.status, "recommendation": r.recommendation,
                  "final_outcome": r.final_outcome, "started_at": r.started_at.isoformat() if r.started_at else None}
                 for r in db.execute(select(Investigation).where(Investigation.dispute_id == d.id)
                                     .order_by(Investigation.run_number)).scalars()],
        "is_latest": inv.id == latest_run(db, d.id).id,
        "attachments": [att_svc.public(a) for a in db.execute(select(Attachment).where(Attachment.dispute_id == d.id)
                                                              .order_by(Attachment.created_at)).scalars()],
        "report": None if not rep else {"content_md": rep.content_md, "claims": rep.claims, "grounding": rep.grounding,
                                        "grounding_score": rep.grounding_score, "model": rep.model,
                                        "prompt_version": rep.prompt_version},
        "ai_suggestions": [{"id": s.id, "agree": s.agree, "outcome": s.outcome, "reasoning": s.reasoning,
                            "by": u.name, "key_name": k.name, "created_at": s.created_at.isoformat()}
                           for s, u, k in db.execute(select(AiSuggestion, User, McpKey)
                                                     .join(User, User.id == AiSuggestion.created_by)
                                                     .join(McpKey, McpKey.id == AiSuggestion.key_id)
                                                     .where(AiSuggestion.investigation_id == inv.id)
                                                     .order_by(AiSuggestion.created_at))],
        "approval": None if not appr else {"decision": appr[0].decision, "final_outcome": appr[0].final_outcome,
                                           "note": appr[0].note, "reviewer": appr[1].name,
                                           "decided_at": appr[0].decided_at.isoformat()},
    }


def _safe_response(m: MissingInfo) -> dict | None:
    if not m.response:
        return None
    r = dict(m.response)
    if m.item == "fraud_declaration":
        r["value"] = "signed"            # the signature (customer's name) stays in the database only
    return r


STATUS_TEXT = {
    "open": "We are investigating", "pending_approval": "Being reviewed by an investigator",
    "awaiting_customer": "Waiting for information from you", "closed": "Decided",
}
OUTCOME_TEXT = {
    "FRAUD_CONFIRMED": "Fraud confirmed: card blocked and money credited back",
    "REFUND": "Refunded", "MERCHANT_DISPUTE": "Dispute raised with the merchant", "DECLINE": "No further action",
    "REQUEST_INFO": "More information needed",
}


def portal_summary(db: Session, d: Dispute) -> dict:
    inv = latest_run(db, d.id)
    final = db.execute(select(Investigation).where(Investigation.dispute_id == d.id, Investigation.final_outcome.isnot(None),
                                                   Investigation.final_outcome != "REQUEST_INFO")
                       .order_by(Investigation.run_number.desc()).limit(1)).scalar_one_or_none()
    return {"dispute_id": d.id, "transaction_id": d.transaction_id, "status": d.status,
            "status_text": STATUS_TEXT.get(d.status, d.status), "created_at": d.created_at.isoformat(),
            "reply_by": d.sla_due_at.isoformat(), "outcome": final.final_outcome if final and d.status == "closed" else None,
            "outcome_text": OUTCOME_TEXT.get(final.final_outcome) if final and d.status == "closed" else None,
            "needs_answer": sum(1 for m in open_items(db, d.id) if m.status != "received") if d.status != "closed" else 0,
            "run_number": inv.run_number}


def portal_detail(db: Session, dispute_id: str, user: User) -> dict:
    """What the customer sees: status, plain-language outcome, what is still needed, their files. No model scores,
    internal evidence or analyst notes."""
    d = db.get(Dispute, dispute_id)
    if not d or d.customer_id != user.customer_id:
        raise NotFound("Dispute not found")
    out = portal_summary(db, d)
    txn = db.execute(select(Transaction).where(Transaction.id == d.transaction_id)).scalar_one_or_none()
    from ..db.models import Merchant
    m = db.get(Merchant, txn.merchant_id) if txn else None
    out["transaction"] = None if not txn else {"id": txn.id, "date": txn.ts.strftime("%Y-%m-%d"),
                                               "amount": float(txn.amount), "currency": txn.currency,
                                               "merchant": m.name if m else ""}
    out["complaint"] = d.complaint_masked
    out["items"] = [] if d.status == "closed" else [
        {"item": i.item, "status": i.status, "form": followup.FORMS.get(i.item, {"label": i.reason, "kind": "text"}),
         "answered_at": i.answered_at.isoformat() if i.answered_at else None} for i in open_items(db, d.id)]
    out["attachments"] = [att_svc.public(a) for a in db.execute(select(Attachment).where(Attachment.dispute_id == d.id)
                                                                .order_by(Attachment.created_at)).scalars()]
    from ..db.models import Notification
    out["messages"] = [{"subject": n.subject, "body": n.body, "at": n.created_at.isoformat()} for n in db.execute(
        select(Notification).where(Notification.user_id == user.id, Notification.dispute_id == d.id,
                                   Notification.channel == "in_app").order_by(Notification.id.desc())).scalars()]
    return out


def _audit_rejected(dispute_id: str, actor: str, name: str, data: bytes, reason: str) -> None:
    """Rejected uploads are audited in their own transaction, because the answer itself is rolled back."""
    import hashlib
    with session_scope() as db:
        audit.record(db, actor, "attachment.rejected", "dispute", dispute_id,
                     {"filename": att_svc.safe_name(name), "size": len(data),
                      "sha256": hashlib.sha256(data).hexdigest(), "reason": reason})
