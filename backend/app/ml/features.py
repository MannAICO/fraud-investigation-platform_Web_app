"""Feature engineering for the fraud model.

No leakage: every feature for a transaction uses only that card's earlier transactions,
exactly as a real-time system would see it at payment time.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from datetime import timedelta

import numpy as np
import pandas as pd

FEATURES = [
    "log_amount", "amount_ratio", "hour", "is_night", "is_online", "is_atm", "is_foreign", "ip_mismatch",
    "new_merchant", "new_device", "merchant_risk", "high_risk_mcc", "is_recurring",
    "txn_count_1h", "txn_count_24h", "amount_sum_24h", "distinct_merchants_1h", "small_txn_count_1h",
    "log_secs_since_prev", "impossible_travel",
]

HIGH_RISK_CATEGORIES = {"crypto", "gift_cards", "jewelry", "gambling"}
RISK_LEVEL = {"low": 0, "medium": 1, "high": 2}

# Plain-English names for the UI and reports
FEATURE_LABELS = {
    "log_amount": "Transaction amount",
    "amount_ratio": "Amount compared with the customer's usual spending",
    "hour": "Time of day",
    "is_night": "Night-time transaction (00:00-05:00)",
    "is_online": "Online (card not present)",
    "is_atm": "ATM withdrawal",
    "is_foreign": "Transaction outside the home country",
    "ip_mismatch": "Device location differs from home country",
    "new_merchant": "First purchase at this merchant",
    "new_device": "Device never used before on this card",
    "merchant_risk": "Merchant risk level",
    "high_risk_mcc": "High-risk merchant type (crypto, gift cards, jewellery, gambling)",
    "is_recurring": "Recurring payment",
    "txn_count_1h": "Transactions in the previous hour",
    "txn_count_24h": "Transactions in the previous 24 hours",
    "amount_sum_24h": "Amount spent in the previous 24 hours",
    "distinct_merchants_1h": "Different merchants in the previous hour",
    "small_txn_count_1h": "Small test-like payments in the previous hour",
    "log_secs_since_prev": "Time since the previous transaction",
    "impossible_travel": "Country change too fast for travel",
}


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """df needs: id, card_id, ts, amount, channel, country, device_id, ip_country, is_recurring,
    merchant_id, category, risk_level, home_country. Returns one feature row per transaction (same order)."""
    df = df.sort_values(["card_id", "ts", "id"]).reset_index(drop=True)
    out = np.zeros((len(df), len(FEATURES)), dtype=float)
    col = {f: i for i, f in enumerate(FEATURES)}

    for _, g in df.groupby("card_id", sort=False):
        seen_merchants: set[str] = set()
        seen_devices: set[str] = set()
        hist: deque = deque()   # (ts, amount, merchant) for the last 24h
        hist90: deque = deque()  # (ts, amount) for the last 90 days
        prev = None
        for i, row in zip(g.index, g.itertuples(index=False)):
            ts = row.ts
            while hist and hist[0][0] < ts - timedelta(hours=24):
                hist.popleft()
            while hist90 and hist90[0][0] < ts - timedelta(days=90):
                hist90.popleft()
            last_hour = [h for h in hist if h[0] >= ts - timedelta(hours=1)]
            amount = float(row.amount)
            median = statistics.median(a for _, a in hist90) if len(hist90) >= 3 else None
            v = out[i]
            v[col["log_amount"]] = math.log1p(amount)
            v[col["amount_ratio"]] = min(amount / median, 50.0) if median else 1.0
            v[col["hour"]] = ts.hour
            v[col["is_night"]] = float(ts.hour < 5)
            v[col["is_online"]] = float(row.channel == "online")
            v[col["is_atm"]] = float(row.channel == "atm")
            v[col["is_foreign"]] = float(row.country != row.home_country)
            v[col["ip_mismatch"]] = float(isinstance(row.ip_country, str) and row.ip_country != row.home_country)
            v[col["new_merchant"]] = float(row.merchant_id not in seen_merchants)
            v[col["new_device"]] = float(isinstance(row.device_id, str) and row.device_id not in seen_devices)
            v[col["merchant_risk"]] = RISK_LEVEL.get(row.risk_level, 0)
            v[col["high_risk_mcc"]] = float(row.category in HIGH_RISK_CATEGORIES)
            v[col["is_recurring"]] = float(bool(row.is_recurring))
            v[col["txn_count_1h"]] = len(last_hour)
            v[col["txn_count_24h"]] = len(hist)
            v[col["amount_sum_24h"]] = math.log1p(sum(h[1] for h in hist))
            v[col["distinct_merchants_1h"]] = len({h[2] for h in last_hour})
            v[col["small_txn_count_1h"]] = sum(1 for h in last_hour if h[1] < 5)
            if prev is not None:
                secs = max((ts - prev.ts).total_seconds(), 1.0)
                v[col["log_secs_since_prev"]] = math.log1p(secs)
                v[col["impossible_travel"]] = float(row.channel == "pos" and prev.channel == "pos"
                                                    and row.country != prev.country and secs < 6 * 3600)
            else:
                v[col["log_secs_since_prev"]] = math.log1p(30 * 86400)
            # update history after computing features (past-only)
            seen_merchants.add(row.merchant_id)
            if isinstance(row.device_id, str):
                seen_devices.add(row.device_id)
            hist.append((ts, amount, row.merchant_id))
            hist90.append((ts, amount))
            prev = row

    feats = pd.DataFrame(out, columns=FEATURES)
    feats.insert(0, "id", df["id"].values)
    return feats


def load_frame(conn_or_engine, where: str = "", params: dict | None = None) -> pd.DataFrame:
    """Load transactions joined with what the features need."""
    sql = f"""
        SELECT t.id, t.card_id, t.ts, t.amount::float AS amount, t.channel, t.country, t.device_id, t.ip_country,
               t.is_recurring, t.merchant_id, m.category, m.risk_level, c.home_country,
               t.is_fraud, t.fraud_pattern, m.name AS merchant_name, c.id AS customer_id
        FROM transactions t
        JOIN merchants m ON m.id = t.merchant_id
        JOIN cards k ON k.id = t.card_id
        JOIN customers c ON c.id = k.customer_id
        {where}
    """
    from sqlalchemy import text
    return pd.read_sql(text(sql), conn_or_engine, params=params or {})
