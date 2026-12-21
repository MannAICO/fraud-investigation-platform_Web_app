"""Investigation report: a list of claims, each citing evidence labels (E1, E2...) and policy sections.

- Template generator (offline): builds claims directly from the evidence. Always grounded.
- LLM generator (OpenAI through LangChain): writes the claims in natural language with a structured
  output schema. Checked by grounding.check(); retried once with feedback; if it still fails, the
  template report is used instead (policy EVR-2.2).
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from ..config import settings

PROMPT_VERSION = "report-v1"
LABELS = {
    "duplicate_charge": "a duplicate charge", "unrecognized_transaction": "an unrecognised or unauthorised transaction",
    "subscription_cancelled": "a charge after cancelling a subscription", "item_not_received": "goods not received",
    "wrong_amount": "a wrong amount charged", "other": "an unclear problem",
}


def C(text: str, evidence: list[str] | None = None, policies: list[str] | None = None, section: str = "Findings") -> dict:
    return {"text": text, "evidence_ids": evidence or [], "policy_ids": policies or [], "section": section}


def template_claims(ev: dict[str, dict], outcome: dict, policies: list[str]) -> list[dict]:
    """ev: evidence type -> {label, content}."""
    claims = []
    st = ev["customer_statement"]
    claims.append(C(f"The customer reports {LABELS[st['content']['extracted']['reason']]}.", [st["label"]], section="Summary"))
    rec = ev["rules_decision"]
    claims.append(C(f"Recommended outcome: {outcome['recommendation']} under policy {outcome['policy_section']}.",
                    [rec["label"]], [outcome["policy_section"]], "Summary"))
    if "transaction" in ev:
        t = ev["transaction"]["content"]
        lbl = ev["transaction"]["label"]
        claims.append(C(f"The disputed transaction {t['id']} is {t['amount']:.2f} {t['currency']} at {t['merchant']} on "
                        f"{t['date']} ({t['channel']}, {t['country']}).", [lbl], section="Transaction"))
        claims.append(C(f"The transaction is {t['age_days']} days old.", [lbl], section="Transaction"))
        if t["device_id"]:
            loc = f" from {t['ip_country']}" if t.get("ip_country") else ""
            claims.append(C(f"It was made online with device {t['device_id']}{loc}.", [lbl], section="Transaction"))
    else:
        lk = ev["transaction_lookup"]
        claims.append(C(f"Transaction {lk['content']['requested_id']} was not found on this customer's account.",
                        [lk["label"]], ["DP-3"], "Transaction"))
    if "account_history" in ev:
        h, lbl = ev["account_history"]["content"], ev["account_history"]["label"]
        text = f"The customer has {h['prior_at_merchant']} earlier transactions at this merchant in the last 90 days"
        text += f", with a 90-day median transaction of {h['median_90d']:.2f}." if h.get("median_90d") else "."
        claims.append(C(text, [lbl], section="Account history"))
    if "ml_score" in ev and ev["ml_score"]["content"].get("available"):
        m, lbl = ev["ml_score"]["content"], ev["ml_score"]["label"]
        verdict = "at or above" if m["flagged"] else "below"
        claims.append(C(f"The fraud model {m['model_version']} scored the transaction {m['probability']:.3f}, {verdict} "
                        f"its threshold of {m['threshold']:.3f}.", [lbl], ["FR-1"], "Fraud model"))
        if m["top_factors"]:
            claims.append(C("Main factors behind the score: " + "; ".join(f["label"].lower() for f in m["top_factors"][:3]) + ".",
                            [lbl], section="Fraud model"))
    if "pattern_findings" in ev:
        p, lbl = ev["pattern_findings"]["content"], ev["pattern_findings"]["label"]
        for f in p["findings"]:
            claims.append(C(f"Pattern found ({f['pattern'].replace('_', ' ')}): {f['detail']}.", [lbl], ["FR-2"], "Patterns"))
        if p["linked_transactions"]:
            claims.append(C(f"{len(p['linked_transactions'])} linked transactions bring the episode total to "
                            f"{p['episode_total']:.2f}.", [lbl], ["FR-6"], "Patterns"))
        if not p["findings"]:
            claims.append(C("No known fraud patterns were found around this transaction.", [lbl], ["FR-2"], "Patterns"))
        if p.get("duplicate_match"):
            d = p["duplicate_match"]
            claims.append(C(f"Transaction {d['id']} on {d['ts'][:10]} is at the same merchant for the same amount "
                            f"({d['amount']:.2f}).", [lbl], ["DUP-1"], "Patterns"))
    if "customer_supplied_info" in ev:
        si, lbl = ev["customer_supplied_info"]["content"], ev["customer_supplied_info"]["label"]
        for a in si["answers"]:
            files = f" ({len(a['attachments'])} file{'s' if len(a['attachments']) != 1 else ''} attached)" if a["attachments"] else ""
            ans = f"{a['answer']:.2f}" if isinstance(a["answer"], (int, float)) else a["answer"]
            claims.append(C(f"Follow-up from the customer, {a['item'].replace('_', ' ')}: {ans}{files}.", [lbl], ["DP-7"],
                            "Follow-up information"))
        if any(a["attachments"] for a in si["answers"]):
            claims.append(C("Attached files must be checked by the analyst before approval; the assistant did not read them.",
                            [lbl], ["ATT-1"], "Follow-up information"))
    claims.append(C(f"Reason for the recommendation: {outcome['explanation']}", [rec["label"]], [outcome["policy_section"]], "Recommendation"))
    for m in outcome["missing"]:
        claims.append(C(f"Still needed from the customer: {m['reason']}.", [rec["label"]], [m["policy"].split(".")[0]], "Missing information"))
    if not outcome["missing"]:
        claims.append(C("No further information is needed from the customer.", [rec["label"]], section="Missing information"))
    claims.append(C("No action is taken until an analyst approves this recommendation.", [], ["DP-5"], "Approval"))
    return claims


class ClaimOut(BaseModel):
    text: str = Field(description="One factual sentence, using only facts from the cited evidence")
    evidence_ids: list[str] = Field(description="Evidence labels that support it, e.g. ['E2']")
    policy_ids: list[str] = Field(default_factory=list, description="Policy section ids, e.g. ['FR-3']")
    section: str = Field(description="Summary, Transaction, Account history, Fraud model, Patterns, Recommendation, "
                                     "Missing information or Approval")


class ReportOut(BaseModel):
    claims: list[ClaimOut]


LLM_PROMPT = """You write fraud investigation reports for bank analysts.
Rules:
- Use ONLY the evidence and policy sections provided. Do not add any fact, number, date or id that is not in them.
- Every claim is one sentence and must cite the evidence labels (E1, E2...) and/or policy ids that support it.
- Copy numbers exactly as they appear in the evidence (you may round, e.g. 0.9804 -> 0.980).
- Start with a Summary claim stating the customer's complaint and the recommended outcome.
- Include the recommendation, its reason, any missing information, and that an analyst must approve.

Evidence (JSON):
{evidence}

Policy sections:
{policies}

Recommended outcome (from the rules engine, do not change it):
{outcome}
{feedback}"""


class LLMReportWriter:
    def __init__(self) -> None:
        from langchain_core.prompts import ChatPromptTemplate
        from langchain_openai import ChatOpenAI

        llm = ChatOpenAI(model=settings.openai_model, temperature=0, api_key=settings.openai_api_key, base_url=settings.openai_base_url, timeout=40)
        self.chain = ChatPromptTemplate.from_template(LLM_PROMPT) | llm.with_structured_output(ReportOut)
        self.model = settings.openai_model

    def write(self, ev: dict[str, dict], outcome: dict, policies: dict[str, str], feedback: str = "") -> list[dict]:
        evidence = {v["label"]: {"type": k, **v["content"]} for k, v in ev.items()}
        out: ReportOut = self.chain.invoke({
            "evidence": json.dumps(evidence, default=str, indent=1),
            "policies": "\n".join(f"{k}: {t}" for k, t in policies.items()),
            "outcome": json.dumps(outcome, default=str),
            "feedback": f"\nYour previous draft had unsupported claims. Fix or remove them:\n{feedback}" if feedback else "",
        })
        return [c.model_dump() for c in out.claims]


def to_markdown(claims: list[dict], header: dict[str, Any], evidence_index: list[dict]) -> str:
    lines = [f"# Investigation report {header['investigation_id']}", "",
             f"Dispute {header['dispute_id']} · Customer {header['customer_id']} · Transaction {header['transaction_id']}", ""]
    order = ["Summary", "Transaction", "Account history", "Fraud model", "Patterns", "Recommendation",
             "Missing information", "Approval"]
    for sec in order + sorted({c.get("section", "Findings") for c in claims} - set(order)):
        items = [c for c in claims if c.get("section", "Findings") == sec]
        if not items:
            continue
        lines += [f"## {sec}", ""]
        for c in items:
            cites = " ".join(f"[{x}]" for x in (c.get("evidence_ids") or []) + (c.get("policy_ids") or []))
            lines.append(f"- {c['text']} {cites}".rstrip())
        lines.append("")
    lines += ["## Evidence index", "", "| Label | Evidence | Source | SHA-256 |", "|---|---|---|---|"]
    for e in evidence_index:
        lines.append(f"| {e['label']} | {e['title']} | {e['source_ref']} | `{e['hash'][:12]}…` |")
    return "\n".join(lines) + "\n"
