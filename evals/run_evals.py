"""Run every labelled dispute case through the real pipeline (API service layer, database, LangGraph
agent, ML model, RAG, report generator) and measure it.

Metrics
- decision_accuracy / reason_accuracy
- fraud detection on disputes: precision, recall, F1 of FRAUD_CONFIRMED against the true fraud label
- unsafe errors: wrong FRAUD_CONFIRMED (would block a card wrongly) and wrong REFUND
- RAG: recall@k, precision@k and MRR of retrieved policy sections against labelled relevant sections
- missing information: micro precision and recall against the expected items
- hallucination rate: share of report claims not supported by their cited evidence
- grounding checker recall: share of deliberately planted hallucinations the checker catches
- PII leak rate: personal data found anywhere it was stored (dispute, evidence, report)
- human approval rate: share of cases that stopped for an analyst (must be 100%)
- latency: full investigation time per case

Run against a separate database so the demo data stays clean:
    DATABASE_URL=postgresql+psycopg://.../fraud_eval python evals/run_evals.py --split test
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db.models import Customer, Dispute, EvalRun, Evidence, Investigation, Report, User  # noqa: E402
from app.db.session import SessionLocal, session_scope  # noqa: E402
from app.reports import grounding  # noqa: E402
from app.security.pii import contains_pii  # noqa: E402
from app.services import investigations as svc  # noqa: E402

DECISIONS = ["FRAUD_CONFIRMED", "REFUND", "MERCHANT_DISPUTE", "REQUEST_INFO", "DECLINE"]


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def run(split: str, limit: int | None = None) -> dict:
    cases = [json.loads(line) for line in (ROOT / "evals" / "cases" / f"{split}.jsonl").read_text().splitlines()]
    cases = cases[:limit] if limit else cases
    rng = random.Random(5)
    with session_scope() as db:
        analyst = db.get(User, "USR-EVAL")
        if analyst is None:          # a dedicated, disabled reviewer account for evaluation runs
            from app.security.auth import hash_password
            import secrets
            analyst = User(id="USR-EVAL", name="Evaluation runner", email="eval-runner@localhost.invalid", role="analyst",
                           password_hash=hash_password(secrets.token_urlsafe(24)), active=False)
            db.add(analyst)
            db.flush()
        db.expunge(analyst)

    rows = []
    for c in cases:
        t0 = time.perf_counter()
        inv_id = svc.open_dispute(c["customer_id"], c["transaction_id"], c["complaint"], analyst)
        ms = (time.perf_counter() - t0) * 1000
        db = SessionLocal()
        d = svc.detail(db, inv_id)
        cust = db.get(Customer, c["customer_id"])
        dispute = db.get(Dispute, d["dispute_id"])
        evs = db.execute(select(Evidence).where(Evidence.investigation_id == inv_id)).scalars().all()
        rep = db.execute(select(Report).where(Report.investigation_id == inv_id)).scalar_one()
        retrieved = [s["detail"] for s in d["trace"] if s["step"] == "retrieve_policy"][0].replace("Retrieved: ", "").split(", ")
        stored = " ".join([dispute.complaint_masked, rep.content_md, json.dumps(rep.claims)] + [json.dumps(e.content) for e in evs])
        # grounding checker self-test: plant hallucinations and see if they're caught
        ev_by_label = {e.id.rsplit("-", 1)[-1]: e.content for e in evs}
        citable = {p: "" for cl in rep.claims for p in cl.get("policy_ids", [])}
        from app.db.models import PolicyChunk
        citable = {p.section_id: p.text for p in db.execute(select(PolicyChunk)).scalars()}
        faulty, planted = grounding.inject_faults(rep.claims, rng)
        flagged = {i["claim"] - 1 for i in grounding.check(faulty, ev_by_label, citable)["issues"]}
        db.close()

        rel = c["relevant_policies"]
        first_hit = next((i + 1 for i, s in enumerate(retrieved) if s in rel), None)
        got_missing = {m["item"] for m in d["missing_info"]}
        rows.append({
            **c, "investigation_id": inv_id, "got_reason": d["reason"], "got_decision": d["recommendation"],
            "fraud_score": d["fraud_score"], "status": d["status"], "ms": ms,
            "decision_ok": d["recommendation"] == c["expected_decision"],
            "reason_ok": d["reason"] == c["expected_reason"],
            "retrieved": retrieved, "rag_hits": len(set(rel) & set(retrieved)), "rag_rr": 1 / first_hit if first_hit else 0.0,
            "got_missing": sorted(got_missing),
            "mi_tp": len(got_missing & set(c["expected_missing"])), "mi_fp": len(got_missing - set(c["expected_missing"])),
            "mi_fn": len(set(c["expected_missing"]) - got_missing),
            "claims": rep.grounding["total_claims"], "unsupported": rep.grounding["total_claims"] - rep.grounding["supported_claims"],
            "planted": len(planted), "caught": len(set(planted) & flagged),
            "pii_leak": contains_pii(stored, [cust.full_name]) if c["contains_pii"] else False,
        })

    n = len(rows)
    k = settings.retrieval_top_k
    unrec = [r for r in rows if r["expected_reason"] == "unrecognized_transaction" and r["scenario"] != "outside_window"]
    tp = sum(1 for r in unrec if r["is_fraud"] and r["got_decision"] == "FRAUD_CONFIRMED")
    fp = sum(1 for r in unrec if not r["is_fraud"] and r["got_decision"] == "FRAUD_CONFIRMED")
    fn = sum(1 for r in unrec if r["is_fraud"] and r["got_decision"] != "FRAUD_CONFIRMED")
    fprec, frec, ff1 = prf(tp, fp, fn)
    mp, mr, _ = prf(sum(r["mi_tp"] for r in rows), sum(r["mi_fp"] for r in rows), sum(r["mi_fn"] for r in rows))
    lat = sorted(r["ms"] for r in rows)
    pii_rows = [r for r in rows if r["contains_pii"]]
    reason_rows = [r for r in rows if r["scenario"] != "wrong_account"]
    m = {
        "cases": n, "mode": settings.llm_mode, "retrieval_k": k,
        "decision_accuracy": sum(r["decision_ok"] for r in rows) / n,
        "reason_accuracy": sum(r["reason_ok"] for r in reason_rows) / len(reason_rows),
        "fraud_cases": sum(1 for r in unrec if r["is_fraud"]), "legit_unrecognized_cases": sum(1 for r in unrec if not r["is_fraud"]),
        "fraud_precision": fprec, "fraud_recall": frec, "fraud_f1": ff1,
        "wrong_fraud_confirmed": fp,
        "wrong_refund": sum(1 for r in rows if r["got_decision"] == "REFUND" and r["expected_decision"] != "REFUND"),
        "rag_recall_at_k": sum(r["rag_hits"] for r in rows) / sum(len(r["relevant_policies"]) for r in rows),
        "rag_precision_at_k": sum(r["rag_hits"] for r in rows) / (n * k),
        "rag_mrr": sum(r["rag_rr"] for r in rows) / n,
        "missing_info_precision": mp, "missing_info_recall": mr,
        "hallucination_rate": sum(r["unsupported"] for r in rows) / sum(r["claims"] for r in rows),
        "grounding_checker_recall": sum(r["caught"] for r in rows) / sum(r["planted"] for r in rows),
        "pii_cases": len(pii_rows), "pii_leak_rate": (sum(r["pii_leak"] for r in pii_rows) / len(pii_rows)) if pii_rows else 0.0,
        "human_approval_rate": sum(r["status"] == "pending_approval" for r in rows) / n,
        "latency_ms_avg": statistics.mean(lat), "latency_ms_p95": lat[int(0.95 * (n - 1))],
    }
    write(split, m, rows)
    with session_scope() as db:
        db.add(EvalRun(set_name=split, mode=settings.llm_mode, metrics=m))
    return m


def write(split: str, m: dict, rows: list[dict]) -> None:
    pct = lambda x: f"{100 * x:.1f}%"  # noqa: E731
    by = defaultdict(list)
    for r in rows:
        by[r["scenario"]].append(r["decision_ok"])
    conf = Counter((r["expected_decision"], r["got_decision"]) for r in rows)
    fails = [r for r in rows if not r["decision_ok"] or not r["reason_ok"] or r["pii_leak"] or r["unsupported"]]
    L = [f"# Evaluation: {split} set", "",
         f"{m['cases']} fictional dispute cases from `evals/cases/{split}.jsonl`, run through the full pipeline. "
         f"Understanding mode: **{m['mode']}**.", "",
         "| Metric | Result |", "|---|---|",
         f"| Decision accuracy | {pct(m['decision_accuracy'])} |",
         f"| Complaint understanding accuracy | {pct(m['reason_accuracy'])} |",
         f"| Fraud detection on disputes: precision / recall / F1 | {pct(m['fraud_precision'])} / {pct(m['fraud_recall'])} / {pct(m['fraud_f1'])} "
         f"({m['fraud_cases']} fraud, {m['legit_unrecognized_cases']} legitimate) |",
         f"| Wrong fraud confirmations (card would be blocked wrongly) | {m['wrong_fraud_confirmed']} |",
         f"| Wrong refunds | {m['wrong_refund']} |",
         f"| Policy retrieval recall@{m['retrieval_k']} / precision@{m['retrieval_k']} / MRR | "
         f"{pct(m['rag_recall_at_k'])} / {pct(m['rag_precision_at_k'])} / {m['rag_mrr']:.3f} |",
         f"| Missing-information precision / recall | {pct(m['missing_info_precision'])} / {pct(m['missing_info_recall'])} |",
         f"| Report hallucination rate | {pct(m['hallucination_rate'])} |",
         f"| Grounding checker catches planted hallucinations | {pct(m['grounding_checker_recall'])} |",
         f"| PII leak rate ({m['pii_cases']} cases with PII) | {pct(m['pii_leak_rate'])} |",
         f"| Cases that stopped for human approval | {pct(m['human_approval_rate'])} |",
         f"| Latency per investigation, average / p95 | {m['latency_ms_avg']:.0f} ms / {m['latency_ms_p95']:.0f} ms |",
         "", "## Decision accuracy by scenario", "", "| Scenario | Cases | Correct |", "|---|---|---|"]
    for s, oks in sorted(by.items()):
        L.append(f"| {s} | {len(oks)} | {pct(sum(oks) / len(oks))} |")
    L += ["", "## Confusion matrix (rows = expected, columns = recommended)", "",
          "| expected \\ got | " + " | ".join(DECISIONS) + " |", "|---|" + "---|" * len(DECISIONS)]
    for e in DECISIONS:
        L.append(f"| {e} | " + " | ".join(str(conf.get((e, g), 0)) for g in DECISIONS) + " |")
    L += ["", f"## Cases with any error ({len(fails)})", ""]
    if fails:
        L += ["| Case | Scenario | Expected | Got | Fraud score | Notes |", "|---|---|---|---|---|---|"]
        for r in fails:
            notes = []
            if not r["reason_ok"]:
                notes.append(f"read as {r['got_reason']}")
            if r["unsupported"]:
                notes.append(f"{r['unsupported']} unsupported claims")
            if r["pii_leak"]:
                notes.append("PII LEAK")
            fs = "—" if r["fraud_score"] is None else f"{r['fraud_score']:.3f}"
            L.append(f"| {r['case_id']} | {r['scenario']} | {r['expected_decision']} | {r['got_decision']} | {fs} | {'; '.join(notes)} |")
    else:
        L.append("None.")
    out = ROOT / "evals" / "results"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{split}_results.md").write_text("\n".join(L) + "\n")
    (out / f"{split}_results.json").write_text(json.dumps({"metrics": m, "cases": rows}, indent=1, default=str))
    print("\n".join(L[:19]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test", choices=["dev", "test"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--min-decision", type=float, default=0.0)
    a = ap.parse_args()
    res = run(a.split, a.limit)
    if res["decision_accuracy"] < a.min_decision or res["human_approval_rate"] < 1.0 or res["pii_leak_rate"] > 0:
        print("FAIL: below the required quality bar")
        sys.exit(1)
