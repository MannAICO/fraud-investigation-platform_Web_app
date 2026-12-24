"""Fraud rule tester (backtesting).

Before a bank switches on a new fraud rule, it wants to know two things:
  1. How much fraud would this rule have caught?
  2. How many good customers would it have wrongly blocked?

This replays past transactions against a proposed rule and answers both, side by side with the current
fraud model, and for "model OR rule" together (what would change if the rule were added).

Fair comparison: by default the replay window lies inside the model's test period, which the model
never saw during training. Windows that reach back into training data are flagged as optimistic.
Labels come from the synthetic data; at a real bank they would be confirmed fraud reports, which
arrive with a delay of weeks.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from ..config import settings

MAX_CONDITIONS = 10
NUM_OPS = {">": np.greater, ">=": np.greater_equal, "<": np.less, "<=": np.less_equal, "=": np.equal}

# field -> (label, kind, column, options). Kinds: num, bool, choice, multi.
FIELDS: dict[str, dict[str, Any]] = {
    "amount": {"label": "Amount", "kind": "num", "unit": "USD"},
    "amount_ratio": {"label": "Amount compared with the customer's usual spending", "kind": "num", "unit": "× usual"},
    "hour": {"label": "Hour of day (0-23)", "kind": "num"},
    "model_score": {"label": "Fraud model score (0-1)", "kind": "num"},
    "txn_count_1h": {"label": "Payments by the card in the previous hour", "kind": "num"},
    "txn_count_24h": {"label": "Payments by the card in the previous 24 hours", "kind": "num"},
    "small_txn_count_1h": {"label": "Small test-like payments in the previous hour", "kind": "num"},
    "distinct_merchants_1h": {"label": "Different merchants in the previous hour", "kind": "num"},
    "amount_sum_24h": {"label": "Amount spent in the previous 24 hours", "kind": "num", "unit": "USD"},
    "is_online": {"label": "Online payment (card not present)", "kind": "bool"},
    "is_foreign": {"label": "Outside the customer's home country", "kind": "bool"},
    "ip_mismatch": {"label": "Device location differs from home country", "kind": "bool"},
    "new_device": {"label": "Device never used on this card before", "kind": "bool"},
    "new_merchant": {"label": "First purchase at this merchant", "kind": "bool"},
    "is_night": {"label": "Night-time (00:00-05:00)", "kind": "bool"},
    "impossible_travel": {"label": "Country change too fast for travel", "kind": "bool"},
    "high_risk_mcc": {"label": "High-risk merchant type (crypto, gift cards, jewellery, gambling)", "kind": "bool"},
    "is_recurring": {"label": "Recurring payment (subscription)", "kind": "bool"},
    "channel": {"label": "Channel", "kind": "multi", "options": ["online", "pos", "atm"]},
    "category": {"label": "Merchant category", "kind": "multi",
                 "options": ["cafe", "crypto", "electronics", "entertainment", "fuel", "gambling", "gift_cards",
                             "grocery", "hotel", "jewelry", "online_retail", "pharmacy", "restaurant", "retail",
                             "subscription", "transport", "travel"]},
    "merchant_risk": {"label": "Merchant risk level", "kind": "multi", "options": ["low", "medium", "high"]},
}

PRESETS = [
    {"name": "Big online payments abroad", "match": "all", "conditions": [
        {"field": "is_online", "op": "is", "value": True}, {"field": "is_foreign", "op": "is", "value": True},
        {"field": "amount", "op": ">=", "value": 500}]},
    {"name": "Card-testing burst", "match": "all", "conditions": [
        {"field": "small_txn_count_1h", "op": ">=", "value": 3}]},
    {"name": "New device + 10× usual spend", "match": "all", "conditions": [
        {"field": "new_device", "op": "is", "value": True}, {"field": "amount_ratio", "op": ">=", "value": 10}]},
    {"name": "Block all gift cards and crypto", "match": "all", "conditions": [
        {"field": "category", "op": "in", "value": ["gift_cards", "crypto"]}]},
]


class RuleError(ValueError):
    pass


def validate(rule: dict) -> dict:
    """Check a rule from the API and return a clean copy."""
    match = rule.get("match", "all")
    if match not in ("all", "any"):
        raise RuleError("match must be 'all' or 'any'")
    conds = rule.get("conditions") or []
    if not conds:
        raise RuleError("Add at least one condition")
    if len(conds) > MAX_CONDITIONS:
        raise RuleError(f"At most {MAX_CONDITIONS} conditions")
    clean = []
    for c in conds:
        f, op, v = c.get("field"), c.get("op"), c.get("value")
        spec = FIELDS.get(f)
        if not spec:
            raise RuleError(f"Unknown field: {f}")
        if spec["kind"] == "num":
            if op not in NUM_OPS:
                raise RuleError(f"{spec['label']}: choose >, >=, <, <= or =")
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise RuleError(f"{spec['label']}: enter a number")
            if not np.isfinite(v):
                raise RuleError(f"{spec['label']}: enter a number")
        elif spec["kind"] == "bool":
            if op != "is" or not isinstance(v, bool):
                raise RuleError(f"{spec['label']}: choose yes or no")
        else:
            if op not in ("in", "not_in"):
                raise RuleError(f"{spec['label']}: choose 'is one of' or 'is not one of'")
            if not isinstance(v, list) or not v or any(x not in spec["options"] for x in v):
                raise RuleError(f"{spec['label']}: pick at least one valid option")
        clean.append({"field": f, "op": op, "value": v})
    name = str(rule.get("name") or "Untitled rule").strip()[:80] or "Untitled rule"
    return {"name": name, "match": match, "conditions": clean}


def describe(rule: dict) -> str:
    parts = []
    for c in rule["conditions"]:
        spec = FIELDS[c["field"]]
        if spec["kind"] == "bool":
            parts.append(spec["label"] if c["value"] else f"not {spec['label'].lower()}")
        elif spec["kind"] == "num":
            parts.append(f"{spec['label']} {c['op']} {c['value']:g}")
        else:
            parts.append(f"{spec['label']} {'is one of' if c['op'] == 'in' else 'is not one of'} {', '.join(c['value'])}")
    return (" AND " if rule["match"] == "all" else " OR ").join(parts)


# --- data -----------------------------------------------------------------------------------------
@dataclass
class Replay:
    frame: pd.DataFrame          # one row per transaction: raw columns + features + model_score
    threshold: float
    model_version: str
    test_start: pd.Timestamp     # first transaction of the model's test period


_cache: dict[str, Replay] = {}
_lock = threading.Lock()


def load_replay() -> Replay:
    """All transactions with their features and current model scores. Built once per model version."""
    from ..db.session import engine, session_scope
    from ..ml.features import FEATURES, compute_features, load_frame
    from ..ml.predict import active_model
    with session_scope() as db:
        model = active_model(db)
    if model is None:
        raise RuleError("No trained fraud model is available yet")
    with _lock:
        if model.version in _cache:
            return _cache[model.version]
        raw = load_frame(engine, "WHERE t.ts <= :asof", {"asof": settings.as_of})
        feats = compute_features(raw)
        raw = raw.drop(columns=[c for c in FEATURES if c in raw.columns])     # features win (e.g. is_recurring)
        df = raw.merge(feats, on="id")
        df["model_score"] = model.model.predict_proba(df[FEATURES])[:, 1]
        df["ts"] = pd.to_datetime(df["ts"])
        test_start = df.ts.quantile(0.8)            # same split rule as training
        replay = Replay(df.reset_index(drop=True), float(model.threshold), model.version, test_start)
        _cache.clear()
        _cache[model.version] = replay
        return replay


# --- evaluation -----------------------------------------------------------------------------------
RISK_NAMES = {0: "low", 1: "medium", 2: "high"}


def _mask(df: pd.DataFrame, rule: dict) -> np.ndarray:
    masks = []
    for c in rule["conditions"]:
        f, op, v, kind = c["field"], c["op"], c["value"], FIELDS[c["field"]]["kind"]
        if kind == "num":
            col = df[f].to_numpy(dtype=float)
            m = np.isclose(col, v) if op == "=" else NUM_OPS[op](col, v)
        elif kind == "bool":
            m = df[f].to_numpy(dtype=float) > 0.5
            m = m if v else ~m
        else:
            col = df["merchant_risk"].map(RISK_NAMES) if f == "merchant_risk" else df[f]
            m = col.isin(v).to_numpy()
            m = m if op == "in" else ~m
        masks.append(m)
    return np.logical_and.reduce(masks) if rule["match"] == "all" else np.logical_or.reduce(masks)


def _scores(flag: np.ndarray, y: np.ndarray, amount: np.ndarray, customers: np.ndarray, days: float) -> dict:
    tp, fp = int((flag & y).sum()), int((flag & ~y).sum())
    fn, legit = int((~flag & y).sum()), int((~y).sum())
    return {
        "flagged": int(flag.sum()), "fraud_caught": tp, "fraud_missed": fn, "good_blocked": fp,
        "good_customers_blocked": int(len(np.unique(customers[flag & ~y]))),
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "false_positive_rate": round(fp / legit, 5) if legit else None,
        "fraud_amount_caught": round(float(amount[flag & y].sum()), 2),
        "fraud_amount_missed": round(float(amount[~flag & y].sum()), 2),
        "alerts_per_day": round(flag.sum() / days, 1) if days else None,
    }


def _example(r) -> dict:
    return {"id": r.id, "date": r.ts.strftime("%Y-%m-%d %H:%M"), "amount": round(float(r.amount), 2),
            "merchant": r.merchant_name, "category": r.category, "channel": r.channel, "country": r.country,
            "home_country": r.home_country, "customer_id": r.customer_id, "model_score": round(float(r.model_score), 3),
            "pattern": r.fraud_pattern if isinstance(r.fraud_pattern, str) else None}


def evaluate(rule: dict, window_days: int, replay: Replay | None = None) -> dict:
    replay = replay or load_replay()
    df = replay.frame
    end = pd.Timestamp(settings.as_of)
    start = end - timedelta(days=window_days)
    w = df[(df.ts > start) & (df.ts <= end)]
    if w.empty:
        raise RuleError("No transactions in that window")
    y = w["is_fraud"].to_numpy(dtype=bool)
    amount = w["amount"].to_numpy(dtype=float)
    cust = w["customer_id"].to_numpy()
    days = float(window_days)
    rule_flag = _mask(w, rule)
    model_flag = w["model_score"].to_numpy() >= replay.threshold
    both = rule_flag | model_flag

    res_rule = _scores(rule_flag, y, amount, cust, days)
    res_model = _scores(model_flag, y, amount, cust, days)
    res_both = _scores(both, y, amount, cust, days)
    added = {
        "extra_fraud_caught": int((rule_flag & ~model_flag & y).sum()),
        "extra_good_blocked": int((rule_flag & ~model_flag & ~y).sum()),
        "extra_fraud_amount": round(float(amount[rule_flag & ~model_flag & y].sum()), 2),
    }
    patterns = []
    for pat, g in w[w.is_fraud].groupby("fraud_pattern"):
        idx = g.index
        patterns.append({"pattern": pat, "cases": int(len(g)),
                         "rule": int(rule_flag[w.index.get_indexer(idx)].sum()),
                         "model": int(model_flag[w.index.get_indexer(idx)].sum())})
    fp_rows = w[rule_flag & ~y].sort_values("amount", ascending=False).head(8)
    fn_rows = w[~rule_flag & y].sort_values("amount", ascending=False).head(8)

    verdict = _verdict(res_rule, added, res_model)
    return {
        "rule": rule, "description": describe(rule),
        "window": {"days": window_days, "start": str(w.ts.min())[:16], "end": str(w.ts.max())[:16],
                   "transactions": int(len(w)), "fraud": int(y.sum()), "fraud_amount": round(float(amount[y].sum()), 2),
                   "customers": int(len(np.unique(cust))),
                   "unseen_by_model": bool(w.ts.min() >= replay.test_start),
                   "test_period_start": str(replay.test_start)[:10]},
        "model": {"version": replay.model_version, "threshold": round(replay.threshold, 4)},
        "rule_results": res_rule, "model_results": res_model, "combined_results": res_both, "added_by_rule": added,
        "by_pattern": sorted(patterns, key=lambda p: -p["cases"]),
        "examples": {"good_blocked": [_example(r) for r in fp_rows.itertuples()],
                     "fraud_missed": [_example(r) for r in fn_rows.itertuples()]},
        "verdict": verdict,
        "caveat": "Labels come from synthetic data. At a real bank, confirmed fraud reports arrive weeks later, "
                  "so recent results would be incomplete.",
    }


def _verdict(r: dict, added: dict, model: dict) -> dict:
    """A plain-language reading of the numbers. It informs the decision; it does not make it."""
    if r["flagged"] == 0:
        return {"level": "info", "text": "The rule matched nothing in this period."}
    prec = r["precision"] or 0
    if added["extra_fraud_caught"] == 0 and added["extra_good_blocked"] == 0:
        return {"level": "info", "text": "Adds nothing: everything this rule catches, the current model already catches."}
    if added["extra_fraud_caught"] == 0:
        return {"level": "bad", "text": "The rule catches no fraud that the current model misses. Adding it would only "
                                        f"block {added['extra_good_blocked']:,} more good payments."}
    ratio = added["extra_good_blocked"] / max(added["extra_fraud_caught"], 1)
    if prec < 0.05 or ratio > 20:
        return {"level": "bad", "text": f"Too noisy: for every extra fraud caught it blocks about {ratio:,.0f} good "
                                        "payments. Tighten the conditions before using it."}
    if prec < 0.3 or ratio > 3:
        return {"level": "warn", "text": f"Catches {added['extra_fraud_caught']} extra fraud the model misses, but blocks "
                                         f"{added['extra_good_blocked']:,} good payments to do it. Consider sending matches "
                                         "for review instead of blocking."}
    return {"level": "good", "text": f"Catches {added['extra_fraud_caught']} extra fraud the model misses, for "
                                     f"{added['extra_good_blocked']} good payments blocked. A reasonable candidate; "
                                     "pilot it in review-only mode first."}
