"""The investigation agent: a LangGraph state graph.

    understand -> fetch_transaction -> score_risk -> analyse_patterns -> retrieve_policy
        -> decide -> write_report -> check_grounding -> human_approval [pauses] -> finalize

Every case pauses at human_approval (policy DP-5.1) using LangGraph's interrupt(). State is
checkpointed in PostgreSQL, so a paused case survives restarts and resumes when an analyst decides.
The raw complaint never enters the graph: it is masked before the graph starts (policy PII-1).
"""

from __future__ import annotations

import atexit
import time
from datetime import datetime, timezone
from typing import Any, Optional, TypedDict

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy import select

from ..config import settings
from . import followup
from ..db.models import Approval, Card, Customer, Investigation, Merchant, MissingInfo, Report, Transaction
from ..db.session import session_scope
from ..ml.predict import active_model
from ..rag.retriever import hybrid_search
from ..reports import grounding
from ..reports.generator import PROMPT_VERSION, LLMReportWriter, template_claims, to_markdown
from ..security.pii import contains_pii
from ..services import audit, evidence as ev_store
from . import patterns as pattern_mod
from .rules import decide as decide_rules
from .understanding import get_understanding

REASON_HINTS = {
    "duplicate_charge": "duplicate charge same merchant same amount 48 hours refund",
    "unrecognized_transaction": "unauthorised unrecognised transaction fraud model score threshold patterns card possession declaration",
    "subscription_cancelled": "subscription recurring cancellation evidence charged after cancellation",
    "item_not_received": "item not received goods delivered contact merchant 15 days",
    "wrong_amount": "wrong amount charged higher agreed price expected amount receipt",
    "other": "required information request description what went wrong",
}


class State(TypedDict, total=False):
    investigation_id: str
    dispute_id: str
    customer_id: str
    transaction_id: str
    complaint_masked: str
    supplied: dict            # follow-up answers from the customer (DP-7)
    facts: dict
    txn: Optional[dict]
    evidence: dict            # evidence type -> {label, content, ...}
    ml: Optional[dict]
    patterns: Optional[dict]
    policies: list
    outcome: dict
    report: dict
    review: dict
    status: str
    trace: list


def _timed(name: str, fn):
    def run(state: State) -> dict:
        t0 = time.perf_counter()
        update, detail = fn(state)
        update["trace"] = list(state.get("trace", [])) + [
            {"step": name, "ms": round((time.perf_counter() - t0) * 1000, 1), "detail": detail}]
        return update
    return run


def _add_ev(state: State, db, type_: str, title: str, source: str, content: dict) -> dict:
    e = ev_store.add(db, state["investigation_id"], type_, title, source, content)
    evs = dict(state.get("evidence", {}))
    evs[type_] = e
    return evs


# --- nodes ---------------------------------------------------------------------------------------
def understand(s: State):
    facts = get_understanding().understand(s["complaint_masked"]).dict()
    supplied = s.get("supplied") or {}
    with session_scope() as db:
        evs = _add_ev(s, db, "customer_statement", "Customer statement (masked) and extracted facts",
                      f"dispute:{s['dispute_id']}", {"complaint_masked": s["complaint_masked"], "extracted": facts})
        if supplied:
            facts = followup.apply(facts, supplied)
            s = {**s, "evidence": evs}
            evs = _add_ev(s, db, "customer_supplied_info", "Follow-up information supplied by the customer",
                          f"dispute:{s['dispute_id']}:followup", {"answers": followup.summary(supplied)})
    extra = f"; follow-up answers: {', '.join(supplied)}" if supplied else ""
    return {"facts": facts, "evidence": evs}, f"{facts['reason']} ({facts['confidence']}) via {facts['source']}{extra}"


def fetch_transaction(s: State):
    with session_scope() as db:
        row = db.execute(select(Transaction, Merchant, Card)
                         .join(Merchant, Merchant.id == Transaction.merchant_id)
                         .join(Card, Card.id == Transaction.card_id)
                         .where(Transaction.id == s["transaction_id"], Card.customer_id == s["customer_id"])).first()
        if not row:
            evs = _add_ev(s, db, "transaction_lookup", "Transaction lookup", "transactions table",
                          {"requested_id": s["transaction_id"], "found_on_customer_account": False})
            return {"txn": None, "evidence": evs}, "Transaction not found on this customer's account"
        t, m, card = row
        cust = db.get(Customer, s["customer_id"])
        txn = {"id": t.id, "date": t.ts.strftime("%Y-%m-%d"), "ts": t.ts.isoformat(sep=" "), "amount": float(t.amount),
               "currency": t.currency, "merchant": m.name, "merchant_category": m.category, "merchant_country": m.country,
               "channel": t.channel, "country": t.country, "device_id": t.device_id, "ip_country": t.ip_country,
               "is_recurring": t.is_recurring, "age_days": (settings.as_of - t.ts).days,
               "card_last4": card.pan_last4, "card_status": card.status, "home_country": cust.home_country}
        evs = _add_ev(s, db, "transaction", f"Transaction record {t.id}", f"transactions:{t.id}", txn)
    return {"txn": txn, "evidence": evs}, f"{txn['merchant']} {txn['amount']:.2f} on {txn['date']}, {txn['age_days']} days old"


def score_risk(s: State):
    if not s.get("txn"):
        return {"ml": None}, "Skipped: no transaction"
    with session_scope() as db:
        model = active_model(db)
        t = db.get(Transaction, s["txn"]["id"])
        ml = model.score(t) if model else {"available": False}
        content = {k: v for k, v in ml.items() if k != "features"}
        evs = _add_ev(s, db, "ml_score", "Fraud model score", f"ml_models:{ml.get('model_version', 'none')}", content)
    if not ml.get("available"):
        return {"ml": ml, "evidence": evs}, "No active model"
    return {"ml": ml, "evidence": evs}, f"p={ml['probability']:.3f} vs threshold {ml['threshold']:.3f} ({'flagged' if ml['flagged'] else 'not flagged'})"


def analyse_patterns(s: State):
    if not s.get("txn"):
        return {"patterns": None}, "Skipped: no transaction"
    with session_scope() as db:
        t = db.get(Transaction, s["txn"]["id"])
        p = pattern_mod.analyse(db, t, s["txn"]["home_country"])
        evs = _add_ev(s, db, "account_history", "Account history (90 days)", f"cards:{t.card_id}",
                      {"home_country": s["txn"]["home_country"], "window_days": 90, "prior_at_merchant": p["prior_at_merchant"],
                       "median_90d": p["median_90d"], "devices_seen_90d": p["devices_seen_90d"]})
        s2 = {**s, "evidence": evs}
        evs = _add_ev(s2, db, "pattern_findings", "Fraud pattern analysis (24h either side)", f"cards:{t.card_id}",
                      {"findings": p["findings"], "linked_transactions": p["linked_transactions"],
                       "linked_count": len(p["linked_transactions"]),
                       "episode_total": p["episode_total"], "duplicate_match": p["duplicate_match"]})
    names = ", ".join(f["pattern"] for f in p["findings"]) or "none"
    return {"patterns": p, "evidence": evs}, f"Patterns: {names}; {len(p['linked_transactions'])} linked txns"


def retrieve_policy(s: State):
    facts, txn, ml = s["facts"], s.get("txn"), s.get("ml") or {}
    context = []
    if not txn:
        context.append("transaction cannot be found customer account required information statement")
    elif txn["age_days"] > 120:
        context.append("filing window 120 days transaction date declined")
    if ml.get("flagged"):
        context.append("fraud confirmed block card provisional credit card possession fraud declaration linked transactions")
    query = f"{s['complaint_masked']} {REASON_HINTS[facts['reason']]} {' '.join(context * 2)}"
    with session_scope() as db:
        hits = hybrid_search(db, query, k=settings.retrieval_top_k)
    return {"policies": hits}, "Retrieved: " + ", ".join(h["section_id"] for h in hits)


def decide(s: State):
    out = decide_rules(s["facts"], s.get("txn"), s.get("ml"), s.get("patterns")).dict()
    with session_scope() as db:
        for m in out["missing"]:
            db.add(MissingInfo(investigation_id=s["investigation_id"], item=m["item"], reason=m["reason"], policy=m["policy"]))
        evs = _add_ev(s, db, "rules_decision", "Rules engine decision", "agents/rules.py", out)
    return {"outcome": out, "evidence": evs}, f"{out['recommendation']} under {out['policy_section']}; missing: {[m['item'] for m in out['missing']] or 'none'}"


def write_report(s: State):
    retrieved = {h["section_id"]: h["text"] for h in s.get("policies", [])}
    with session_scope() as db:
        from ..db.models import PolicyChunk
        rows = db.execute(select(PolicyChunk.section_id, PolicyChunk.text)).all()
    all_policies = {sid: text for sid, text in rows}
    # policies the report may cite: retrieved ones plus any the decision and missing items rely on
    needed = {s["outcome"]["policy_section"], "DP-5", "FR-1", "FR-2", "FR-6", "DUP-1", "DP-3"} | \
             {m["policy"].split(".")[0] for m in s["outcome"]["missing"]} | ({"DP-7", "ATT-1"} if s.get("supplied") else set())
    citable = {**retrieved, **{k: v for k, v in all_policies.items() if k in needed}}
    ev_by_label = {v["label"]: v["content"] for v in s["evidence"].values()}
    model, fallback, attempts = "template", False, 0
    claims = template_claims(s["evidence"], s["outcome"], list(citable))
    if settings.openai_api_key:
        writer = LLMReportWriter()
        feedback = ""
        for attempts in (1, 2):
            try:
                draft = writer.write(s["evidence"], s["outcome"], citable, feedback)
            except Exception as exc:
                feedback, draft = "", None
                fallback = True
                break
            g = grounding.check(draft, ev_by_label, citable)
            if g["hallucination_rate"] == 0:
                claims, model, fallback = draft, writer.model, False
                break
            feedback = "\n".join(f"Claim {i['claim']}: {'; '.join(i['problems'])}" for i in g["issues"])
            fallback = True
    g = grounding.check(claims, ev_by_label, citable)
    return {"report": {"claims": claims, "grounding": g, "model": model, "fallback": fallback, "attempts": attempts,
                       "citable_policies": citable}}, \
        f"{len(claims)} claims via {model}{' (LLM draft failed grounding, used template)' if fallback else ''}"


def check_grounding(s: State):
    r = s["report"]
    g = r["grounding"]
    evidence_index = [{"label": v["label"], "title": v["title"], "source_ref": v["source_ref"], "hash": v["hash"]}
                      for v in sorted(s["evidence"].values(), key=lambda v: int(v["label"][1:]))]
    md = to_markdown(r["claims"], {"investigation_id": s["investigation_id"], "dispute_id": s["dispute_id"],
                                   "customer_id": s["customer_id"], "transaction_id": s["transaction_id"]}, evidence_index)
    with session_scope() as db:
        db.add(Report(id=f"{s['investigation_id']}-R1", investigation_id=s["investigation_id"], content_md=md,
                      claims=r["claims"], grounding={**g, "fallback_to_template": r["fallback"], "attempts": r["attempts"]},
                      grounding_score=g["grounding_score"], model=r["model"], prompt_version=PROMPT_VERSION))
    return {}, f"Grounding {g['supported_claims']}/{g['total_claims']} claims supported (hallucination rate {g['hallucination_rate']:.0%})"


def human_approval(s: State):
    decision = interrupt({"investigation_id": s["investigation_id"], "recommendation": s["outcome"]["recommendation"]})
    status = "approved" if decision.get("approve") else "rejected"
    return {"review": decision, "status": status}, f"{status.title()} by {decision.get('reviewer_name')}"


def finalize(s: State):
    review, inv_id = s["review"], s["investigation_id"]
    final = s["outcome"]["recommendation"] if review.get("approve") else review.get("final_outcome") or "DECLINE"
    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        inv.status, inv.final_outcome, inv.completed_at = s["status"], final, datetime.now(timezone.utc).replace(tzinfo=None)
        db.add(Approval(investigation_id=inv_id, reviewer_id=review["reviewer_id"],
                        decision="approve" if review.get("approve") else "reject", final_outcome=final, note=review.get("note")))
        from ..db.models import Dispute
        # REQUEST_INFO keeps the dispute open until the customer answers (DP-7); everything else closes it
        db.get(Dispute, s["dispute_id"]).status = "awaiting_customer" if final == "REQUEST_INFO" else "closed"
        actions = []
        if final == "FRAUD_CONFIRMED" and s.get("txn"):
            card = db.execute(select(Card).join(Transaction, Transaction.card_id == Card.id)
                              .where(Transaction.id == s["txn"]["id"])).scalar_one()
            card.status = "blocked"
            actions.append(f"card {card.id} blocked")
        audit.record(db, review["reviewer_id"], f"investigation.{s['status']}", "investigation", inv_id,
                     {"recommendation": s["outcome"]["recommendation"], "final_outcome": final,
                      "note": review.get("note"), "actions": actions})
    return {"status": s["status"]}, f"Final outcome {final}" + (f"; {', '.join(actions)}" if actions else "")


# --- graph ---------------------------------------------------------------------------------------
NODES = [("understand", understand), ("fetch_transaction", fetch_transaction), ("score_risk", score_risk),
         ("analyse_patterns", analyse_patterns), ("retrieve_policy", retrieve_policy), ("decide", decide),
         ("write_report", write_report), ("check_grounding", check_grounding),
         ("human_approval", human_approval), ("finalize", finalize)]

_pool: Optional[ConnectionPool] = None
_graph = None


def setup_checkpointer() -> None:
    """Create LangGraph's checkpoint tables. Run once at deploy or startup, BEFORE serving requests:
    it builds indexes CONCURRENTLY, which waits for every open transaction to finish."""
    with ConnectionPool(settings.psycopg_url, min_size=1, max_size=1, open=True,
                        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}) as pool:
        PostgresSaver(pool).setup()


def get_graph():
    global _pool, _graph
    if _graph is None:
        _pool = ConnectionPool(settings.psycopg_url, max_size=5, open=True,
                               kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
        atexit.register(_pool.close)
        saver = PostgresSaver(_pool)
        g = StateGraph(State)
        for name, fn in NODES:
            g.add_node(name, _timed(name, fn))
        g.add_edge(START, NODES[0][0])
        for (a, _), (b, _) in zip(NODES, NODES[1:]):
            g.add_edge(a, b)
        g.add_edge(NODES[-1][0], END)
        _graph = g.compile(checkpointer=saver)
    return _graph


def assert_masked(text: str, names: list[str]) -> None:
    if contains_pii(text, names):
        raise ValueError("Complaint still contains personal data after masking")
