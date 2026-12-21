"""Investigator-style pattern checks around the disputed transaction (policy FR-2 and FR-6).

Unlike the real-time model, an investigation happens afterwards, so it may look at activity on
both sides of the disputed transaction (24 hours either way) to find the whole fraud episode.
"""

from __future__ import annotations

import statistics
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Merchant, Transaction


def _row(t: Transaction, m: Merchant) -> dict[str, Any]:
    return {"id": t.id, "ts": t.ts.isoformat(sep=" "), "merchant": m.name, "amount": float(t.amount),
            "channel": t.channel, "country": t.country, "device_id": t.device_id}


def analyse(db: Session, txn: Transaction, home_country: str) -> dict[str, Any]:
    rows = db.execute(
        select(Transaction, Merchant).join(Merchant, Merchant.id == Transaction.merchant_id)
        .where(Transaction.card_id == txn.card_id, Transaction.ts >= txn.ts - timedelta(days=90),
               Transaction.ts <= txn.ts + timedelta(hours=24))
        .order_by(Transaction.ts)).all()
    before = [(t, m) for t, m in rows if t.ts < txn.ts]
    window = [(t, m) for t, m in rows if abs((t.ts - txn.ts).total_seconds()) <= 24 * 3600 and t.id != txn.id]
    merchant = next(m for t, m in rows if t.id == txn.id)

    findings: list[dict[str, Any]] = []
    linked: dict[str, dict] = {}

    # Card testing: several small online payments within 3 hours of the disputed one
    near = [(t, m) for t, m in rows if abs((t.ts - txn.ts).total_seconds()) <= 3 * 3600 and t.channel == "online"]
    small = [(t, m) for t, m in near if float(t.amount) < 5]
    if len(small) >= 3:
        findings.append({"pattern": "card_testing", "detail": f"{len(small)} small online payments under 5.00 within 3 hours",
                         "transactions": [t.id for t, _ in small]})
        for t, m in near:
            linked[t.id] = _row(t, m)

    # New device / account takeover: device first seen in the last 24 hours (a fraudster's device
    # usually appears in a burst, so "seen 10 minutes ago" still counts as new)
    seen_devices = {t.device_id for t, _ in before if t.device_id and t.ts < txn.ts - timedelta(hours=24)}
    if txn.device_id and txn.device_id not in seen_devices:
        same_dev = [(t, m) for t, m in window if t.device_id == txn.device_id]
        detail = "Device not used on this card before the last 24 hours (checked 90 days)"
        if txn.ip_country and txn.ip_country != home_country:
            detail += f", connecting from {txn.ip_country} (home {home_country})"
        findings.append({"pattern": "new_device", "detail": detail, "transactions": [t.id for t, _ in same_dev]})
        for t, m in same_dev:
            linked[t.id] = _row(t, m)

    # Impossible travel: in-person payments in different countries less than 6 hours apart
    pos = [(t, m) for t, m in rows if t.channel == "pos" and abs((t.ts - txn.ts).total_seconds()) <= 24 * 3600]
    for (a, ma), (b, mb) in zip(pos, pos[1:]):
        if a.country != b.country and (b.ts - a.ts).total_seconds() < 6 * 3600 and txn.id in (a.id, b.id):
            findings.append({"pattern": "impossible_travel",
                             "detail": f"In-person payments in {a.country} and {b.country} "
                                       f"{(b.ts - a.ts).total_seconds() / 3600:.1f} hours apart",
                             "transactions": [a.id, b.id]})
            for t, m in ((a, ma), (b, mb)):
                if t.id != txn.id:
                    linked[t.id] = _row(t, m)
            break

    # Foreign in-person spending on the same day (stolen card used abroad)
    if txn.channel == "pos" and txn.country != home_country:
        same_country = [(t, m) for t, m in window if t.country == txn.country and t.channel == "pos"]
        findings.append({"pattern": "foreign_card_present",
                         "detail": f"In-person payment in {txn.country}, outside home country {home_country}",
                         "transactions": [t.id for t, _ in same_country]})

    # Unusual amount
    amounts = [float(t.amount) for t, _ in before]
    median = statistics.median(amounts) if len(amounts) >= 3 else None
    if median and float(txn.amount) > 3 * median:
        findings.append({"pattern": "unusual_amount",
                         "detail": f"Amount {float(txn.amount):.2f} is {float(txn.amount) / median:.1f}x the 90-day median of {median:.2f}",
                         "transactions": []})

    # Duplicate match (policy DUP-1): same merchant, same amount, within 48 hours
    dup = None
    for t, m in rows:
        if t.id != txn.id and t.merchant_id == txn.merchant_id and abs(float(t.amount) - float(txn.amount)) < 0.005 \
                and abs((t.ts - txn.ts).total_seconds()) <= 48 * 3600:
            dup = _row(t, m)
            break
    if dup is None:   # also look slightly further ahead for the matching charge
        later = db.execute(select(Transaction, Merchant).join(Merchant, Merchant.id == Transaction.merchant_id)
                           .where(Transaction.card_id == txn.card_id, Transaction.merchant_id == txn.merchant_id,
                                  Transaction.id != txn.id, Transaction.amount == txn.amount,
                                  Transaction.ts.between(txn.ts - timedelta(hours=48), txn.ts + timedelta(hours=48)))).first()
        if later:
            dup = _row(*later)

    prior_at_merchant = sum(1 for t, _ in before if t.merchant_id == txn.merchant_id)
    episode_total = float(txn.amount) + sum(v["amount"] for v in linked.values())
    return {
        "findings": findings,
        "linked_transactions": list(linked.values()),
        "episode_total": round(episode_total, 2),
        "duplicate_match": dup,
        "prior_at_merchant": prior_at_merchant,
        "median_90d": round(median, 2) if median else None,
        "devices_seen_90d": len(seen_devices),
        "merchant": {"name": merchant.name, "category": merchant.category, "country": merchant.country,
                     "risk_level": merchant.risk_level},
    }
