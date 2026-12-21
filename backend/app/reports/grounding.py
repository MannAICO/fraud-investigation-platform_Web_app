"""Grounding check: is every claim in a report backed by the evidence it cites? (policy EVR-2)

A claim is supported only if:
1. it cites at least one evidence label (E1, E2...) or policy section (FR-3...),
2. every citation exists in this investigation, and
3. every number, date and transaction id in the claim appears in the cited evidence or policy text
   (numbers may be rounded, e.g. 0.9804 supports "0.980" and "98.0%").

Hallucination rate = unsupported claims / all claims.
"""

from __future__ import annotations

import json
import re
from typing import Any

NUM = re.compile(r"(?<![A-Za-z0-9-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(%?)(?![A-Za-z0-9])")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
IDS = re.compile(r"\b(?:TXN|CUST|CARD|MER)-\d+\b")
CITE_TAG = re.compile(r"\[(?:E\d+|[A-Z]+-\d+(?:\.\d+)?)\]")
SECTION_NUM = re.compile(r"\b[A-Z]{2,4}-\d+(?:\.\d+)?\b")


def _numbers(text: str) -> list[tuple[float, int, bool]]:
    """(value, decimals, is_percent) for each number, ignoring citation tags, policy ids, dates and entity ids."""
    clean = CITE_TAG.sub(" ", text)
    clean = SECTION_NUM.sub(" ", clean)
    clean = DATE.sub(" ", clean)
    clean = IDS.sub(" ", clean)
    out = []
    for m in NUM.finditer(clean):
        raw = m.group(1).replace(",", "")
        dec = len(raw.split(".")[1]) if "." in raw else 0
        out.append((float(raw), dec, m.group(2) == "%"))
    return out


def _source_numbers(blob: str) -> list[float]:
    return [float(m.group(1).replace(",", "")) for m in NUM.finditer(blob)]


def _matches(value: float, dec: int, pct: bool, sources: list[float]) -> bool:
    for s in sources:
        for cand in ((s, s * 100) if pct else (s,)):
            if round(cand, dec) == round(value, dec) or abs(cand - value) < 1e-9:
                return True
    return False


def check(claims: list[dict[str, Any]], evidence: dict[str, dict], policies: dict[str, str]) -> dict[str, Any]:
    """evidence: label -> content dict; policies: section id -> text."""
    results = []
    for i, c in enumerate(claims):
        problems = []
        evs, pols = c.get("evidence_ids") or [], c.get("policy_ids") or []
        if not evs and not pols:
            problems.append("no citation")
        unknown = [e for e in evs if e not in evidence] + [p for p in pols if p not in policies]
        if unknown:
            problems.append(f"unknown citation: {', '.join(unknown)}")
        blob = " ".join(json.dumps(evidence[e], default=str) for e in evs if e in evidence) + " " + \
               " ".join(f"{p} {policies[p]}" for p in pols if p in policies)
        text = c.get("text", "")
        nums = _source_numbers(blob)
        bad_nums = [f"{v:g}{'%' if p else ''}" for v, d, p in _numbers(text) if not _matches(v, d, p, nums)]
        if bad_nums:
            problems.append(f"numbers not in cited evidence: {', '.join(bad_nums)}")
        bad_dates = [d for d in DATE.findall(text) if d not in blob]
        if bad_dates:
            problems.append(f"dates not in cited evidence: {', '.join(bad_dates)}")
        bad_ids = [x for x in IDS.findall(text) if x not in blob]
        if bad_ids:
            problems.append(f"ids not in cited evidence: {', '.join(bad_ids)}")
        results.append({"claim": i + 1, "supported": not problems, "problems": problems})
    total = len(results)
    supported = sum(r["supported"] for r in results)
    return {"total_claims": total, "supported_claims": supported,
            "grounding_score": round(supported / total, 4) if total else 1.0,
            "hallucination_rate": round(1 - supported / total, 4) if total else 0.0,
            "issues": [r for r in results if not r["supported"]]}


def inject_faults(claims: list[dict[str, Any]], rng) -> tuple[list[dict[str, Any]], list[int]]:
    """Plant three kinds of hallucination in a copy of a report, to test that check() catches them:
    a changed number, a made-up citation, and an uncited statement. Returns (claims, planted indexes)."""
    claims = [dict(c) for c in claims]
    planted = []
    numeric = [i for i, c in enumerate(claims) if _numbers(c["text"])]
    if numeric:
        i = int(rng.choice(numeric))
        v, d, p = _numbers(claims[i]["text"])[0]
        old = f"{v:.{d}f}"
        new = f"{v * 1.37 + 3:.{d}f}"
        if old in claims[i]["text"]:
            claims[i]["text"] = claims[i]["text"].replace(old, new, 1)
            planted.append(i)
    claims.append({"text": "The customer previously reported fraud on this card.", "evidence_ids": ["E99"], "policy_ids": []})
    planted.append(len(claims) - 1)
    claims.append({"text": "The merchant has a history of complaints from other customers.", "evidence_ids": [], "policy_ids": []})
    planted.append(len(claims) - 1)
    return claims, planted
