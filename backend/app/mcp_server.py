"""MCP server: lets an AI assistant such as Claude work on fraud cases through the Model Context Protocol.

Human in the loop by design: the assistant can read cases, search the bank's policies and *suggest* a decision,
but no tool here can approve, reject, block a card or refund. Only an analyst can do that, in the app.

Connect with a personal access key created on the Account page:  POST {PUBLIC_URL}/mcp
with the header  Authorization: Bearer fipk_...   (Streamable HTTP transport, stateless, JSON responses).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import func, select
from starlette.responses import JSONResponse

from .config import settings
from .db.models import AiSuggestion, Customer, Dispute, Investigation, McpKey, MLModel, User
from .db.session import session_scope
from .rag.retriever import hybrid_search
from .security.pii import mask_pii
from .services import audit, investigations as svc, mcp_keys

DECIDERS = ("analyst", "admin")
Outcome = Literal["FRAUD_CONFIRMED", "REFUND", "MERCHANT_DISPUTE", "REQUEST_INFO", "DECLINE"]

INSTRUCTIONS = """Tools for a bank's card dispute and fraud investigation platform. All data is synthetic.
You can list cases, open a case (evidence, fraud score, policy-cited report), search the bank's policies, and see
platform statistics. You may suggest a decision with suggest_decision, but you cannot make one: an analyst
reviews every suggestion and decides in the app. Customer names, emails, phone and card numbers are masked."""

mcp = MCPServer(name="fraud-investigation-platform", title="Fraud Investigation Platform",
                instructions=INSTRUCTIONS, log_level="WARNING")


# --- who is calling ---------------------------------------------------------------------------------
def _caller(ctx: Context) -> tuple[int, str, str]:
    """(key id, user id, role) set by the authenticating ASGI wrapper below; never read from client headers."""
    state = getattr(ctx.request_context.request, "state", None)
    key_id = getattr(state, "mcp_key_id", None)
    if key_id is None:
        raise ToolError("Not authenticated")
    return key_id, state.mcp_user_id, state.mcp_role


def _masked(data: Any, names: list[str]) -> Any:
    """Mask personal data in everything that leaves the platform for an external AI model (policy PII-1)."""
    text, _ = mask_pii(json.dumps(data, default=str), names)
    return json.loads(text)


def _find_investigation(db, case_id: str) -> Investigation:
    inv = db.get(Investigation, case_id)
    if inv is None and db.get(Dispute, case_id) is not None:
        inv = svc.latest_run(db, case_id)
    if inv is None:
        raise ToolError(f"No case with id {case_id!r}. Use list_cases to find case ids.")
    return inv


# --- tools: read ------------------------------------------------------------------------------------
@mcp.tool()
def list_cases(status: Literal["pending_approval", "awaiting_customer", "closed", "all"] = "pending_approval",
               limit: int = 20, *, ctx: Context) -> dict:
    """List dispute cases, newest first. status: pending_approval (waiting for an analyst's decision, the default),
    awaiting_customer (waiting for the customer to send information), closed, or all."""
    _caller(ctx)
    limit = max(1, min(limit, 50))
    with session_scope() as db:
        latest = (select(Investigation.dispute_id, func.max(Investigation.run_number).label("rn"))
                  .group_by(Investigation.dispute_id).subquery())
        stmt = (select(Dispute, Investigation).join(Investigation, Investigation.dispute_id == Dispute.id)
                .join(latest, (latest.c.dispute_id == Investigation.dispute_id) & (latest.c.rn == Investigation.run_number))
                .order_by(Dispute.created_at.desc()).limit(limit))
        if status == "awaiting_customer":
            stmt = stmt.where(Dispute.status == "awaiting_customer")
        elif status == "closed":
            stmt = stmt.where(Dispute.status == "closed")
        elif status == "pending_approval":
            stmt = stmt.where(Investigation.status == "pending_approval")
        cases = [{"case_id": d.id, "investigation_id": i.id, "transaction_id": d.transaction_id, "reason": i.reason,
                  "recommendation": i.recommendation, "fraud_score": i.fraud_score, "status": i.status,
                  "case_status": d.status, "priority": d.priority, "decide_by": d.sla_due_at.date().isoformat(),
                  "final_outcome": i.final_outcome} for d, i in db.execute(stmt).all()]
    return {"count": len(cases), "cases": cases}


@mcp.tool()
def get_case(case_id: str, *, ctx: Context) -> dict:
    """Open one case by its case id (DSP-...) or investigation id (INV-...): the customer's complaint, fraud-model score and
    signals, the platform's recommendation and the policy it cites, the evidence, the cited report, missing
    information, the analyst's decision if made, and earlier AI suggestions. Personal data is masked."""
    _, user_id, _ = _caller(ctx)
    with session_scope() as db:
        inv = _find_investigation(db, case_id)
        d = svc.detail(db, inv.id)
        names = [c.full_name for c in db.execute(select(Customer).where(Customer.id == d["customer_id"])).scalars()]
        audit.record(db, user_id, "mcp.case_viewed", "investigation", inv.id, {"via": "mcp"})
    case = {
        "case_id": d["dispute_id"], "investigation_id": d["investigation_id"], "run_number": d["run_number"],
        "is_latest_run": d["is_latest"], "status": d["status"], "case_status": d["dispute_status"],
        "priority": d["priority"], "decide_by": d["sla_due_at"][:10], "transaction_id": d["transaction_id"],
        "complaint": d["complaint_masked"], "reason": d["reason"], "reason_confidence": d["reason_confidence"],
        "fraud_score": d["fraud_score"], "fraud_signals": d["signals"], "recommendation": d["recommendation"],
        "policy_section": d["policy_section"], "explanation": d["explanation"], "card_status_now": d["card_status_now"],
        "evidence": [{"label": e["label"], "type": e["type"], "title": e["title"], "content": e["content"]}
                     for e in d["evidence"]],
        "missing_information": [{"item": m["item"], "reason": m["reason"], "status": m["status"]} for m in d["missing_info"]],
        "report_markdown": d["report"]["content_md"] if d["report"] else None,
        "report_grounding_score": d["report"]["grounding_score"] if d["report"] else None,
        "analyst_decision": d["approval"] and {k: d["approval"][k] for k in ("decision", "final_outcome", "note", "decided_at")},
        "ai_suggestions": d["ai_suggestions"],
        "can_be_decided": d["status"] == "pending_approval" and d["is_latest"],
    }
    return _masked(case, names)


@mcp.tool()
def search_policies(query: str, limit: int = 5, *, ctx: Context) -> dict:
    """Search the bank's dispute and fraud policies (hybrid keyword + vector search). Use the section ids to cite."""
    _caller(ctx)
    with session_scope() as db:
        hits = hybrid_search(db, query, k=max(1, min(limit, 10)))
    return {"results": [{"section_id": h["section_id"], "title": h["title"], "text": h["text"]} for h in hits]}


@mcp.tool()
def get_platform_stats(*, ctx: Context) -> dict:
    """Case counts by status and the active fraud model's test metrics."""
    _caller(ctx)
    with session_scope() as db:
        counts = dict(db.execute(select(Investigation.status, func.count()).where(Investigation.status != "superseded")
                                 .group_by(Investigation.status)).all())
        model = db.execute(select(MLModel).where(MLModel.is_active.is_(True))).scalar_one_or_none()
        return {"investigations_by_status": counts,
                "fraud_model": None if not model else {"version": model.version, "algorithm": model.algorithm,
                                                       "threshold": model.threshold, "test_metrics": model.metrics}}


# --- tools: suggest (never decide) ------------------------------------------------------------------
@mcp.tool()
def suggest_decision(investigation_id: str, agree_with_recommendation: bool, reasoning: str,
                     suggested_outcome: Optional[Outcome] = None, *, ctx: Context) -> dict:
    """Suggest a decision on a case waiting for approval. This does NOT decide anything, block a card or move money:
    the suggestion is shown to the analyst on the case page, and only the analyst can approve or reject.
    If you disagree with the platform's recommendation, give suggested_outcome. Explain your reasoning, citing
    evidence labels (E1, E2...) and policy section ids."""
    key_id, user_id, role = _caller(ctx)
    if role not in DECIDERS:
        raise ToolError("Auditor keys are read-only and cannot suggest decisions")
    reasoning = (reasoning or "").strip()
    if len(reasoning) < 10:
        raise ToolError("Please explain the reasoning (at least a sentence).")
    with session_scope() as db:
        inv = _find_investigation(db, investigation_id)
        if inv.status != "pending_approval" or inv.id != svc.latest_run(db, inv.dispute_id).id:
            raise ToolError(f"This case can't take a suggestion: it is {inv.status}"
                             f"{'' if inv.id == svc.latest_run(db, inv.dispute_id).id else ' and superseded'}.")
        if agree_with_recommendation:
            outcome = inv.recommendation
        elif not suggested_outcome or suggested_outcome == inv.recommendation:
            raise ToolError("You disagreed with the recommendation, so give a different suggested_outcome.")
        else:
            outcome = suggested_outcome
        names = [c.full_name for c in db.execute(select(Customer).join(Dispute, Dispute.customer_id == Customer.id)
                                                 .where(Dispute.id == inv.dispute_id)).scalars()]
        text, _ = mask_pii(reasoning[:2000], names)
        s = AiSuggestion(investigation_id=inv.id, agree=agree_with_recommendation, outcome=outcome, reasoning=text,
                         key_id=key_id, created_by=user_id,
                         created_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(s)
        db.flush()
        audit.record(db, user_id, "mcp.suggested", "investigation", inv.id,
                     {"suggestion_id": s.id, "outcome": outcome, "agree": agree_with_recommendation, "key_id": key_id})
        return {"saved": True, "suggestion_id": s.id, "suggested_outcome": outcome,
                "next_step": "An analyst must review this and approve or reject the case in the app. Nothing has changed yet.",
                "case_url": f"{settings.public_url.rstrip('/')}/cases/{inv.id}"}


# --- HTTP endpoint with key authentication ----------------------------------------------------------
def _allowed_hosts() -> list[str]:
    hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "testserver"]
    public = settings.public_url.split("://")[-1].strip("/").split("/")[0]
    if public:
        hosts.append(public)
    return hosts


# Builds the session manager. Stateless + JSON: each request stands alone, which suits a small web service.
mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(
    allowed_hosts=_allowed_hosts(), allowed_origins=[settings.public_url.rstrip("/"), "http://localhost:8000"]))


class McpEndpoint:
    """ASGI endpoint for /mcp: checks the personal access key, then hands the request to the MCP session manager."""

    async def __call__(self, scope, receive, send) -> None:
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        auth = headers.get("authorization", "")
        key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        with session_scope() as db:
            found = mcp_keys.resolve(db, key)
            info = (found[0].id, found[1].id, found[1].role) if found else None
        if info is None:
            resp = JSONResponse({"error": "Missing or invalid access key. Create one on the Account page of the app "
                                          "and send it as: Authorization: Bearer fipk_..."}, status_code=401,
                                headers={"WWW-Authenticate": 'Bearer realm="fraud-investigation-platform"'})
            await resp(scope, receive, send)
            return
        scope.setdefault("state", {})
        scope["state"].update({"mcp_key_id": info[0], "mcp_user_id": info[1], "mcp_role": info[2]})
        await mcp.session_manager.handle_request(scope, receive, send)


endpoint = McpEndpoint()
