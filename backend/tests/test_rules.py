"""Fraud rule tester: exact counts on a small hand-made dataset, validation, and the API."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import pytest

from tests.conftest import login


def _replay():
    """Six payments in the last few days. Fraud: t1, t2, t3. The model flags t1 and t5."""
    from app.config import settings
    from app.ml.features import FEATURES
    from app.rules.tester import Replay
    now = pd.Timestamp(settings.as_of)
    rows = [
        # id, amount, online, foreign, fraud, pattern, score, customer, category
        ("t1", 900, 1, 1, True, "account_takeover", 0.97, "C1", "electronics"),
        ("t2", 800, 1, 1, True, "cnp_stealth", 0.20, "C2", "gift_cards"),
        ("t3", 3, 1, 0, True, "card_testing", 0.30, "C3", "online_retail"),
        ("t4", 700, 1, 1, False, None, 0.10, "C4", "travel"),       # a good customer abroad
        ("t5", 50, 0, 0, False, None, 0.95, "C5", "grocery"),       # model false positive
        ("t6", 20, 0, 0, False, None, 0.01, "C4", "cafe"),
    ]
    data = []
    for i, (tid, amt, online, foreign, fraud, pat, score, cust, cat) in enumerate(rows):
        r = {f: 0.0 for f in FEATURES}
        r.update(is_online=online, is_foreign=foreign)
        r.update(id=tid, ts=now - timedelta(days=1, hours=i), amount=float(amt), is_fraud=fraud, fraud_pattern=pat,
                 model_score=score, customer_id=cust, category=cat, channel="online" if online else "pos",
                 merchant_name=f"M{i}", country="GB" if foreign else "IN", home_country="IN", merchant_risk=0)
        data.append(r)
    return Replay(pd.DataFrame(data), threshold=0.9, model_version="test-model", test_start=now - timedelta(days=30))


def test_exact_counts():
    from app.rules import tester
    rule = tester.validate({"name": "Big online abroad", "match": "all", "conditions": [
        {"field": "is_online", "op": "is", "value": True}, {"field": "is_foreign", "op": "is", "value": True},
        {"field": "amount", "op": ">=", "value": 500}]})
    r = tester.evaluate(rule, 7, _replay())
    R, M, C, A = r["rule_results"], r["model_results"], r["combined_results"], r["added_by_rule"]
    assert (R["fraud_caught"], R["good_blocked"], R["fraud_missed"]) == (2, 1, 1)          # t1,t2 | t4 | t3
    assert R["good_customers_blocked"] == 1 and R["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert R["fraud_amount_caught"] == 1700.0 and R["fraud_amount_missed"] == 3.0
    assert (M["fraud_caught"], M["good_blocked"]) == (1, 1)                                 # t1 | t5
    assert (C["fraud_caught"], C["good_blocked"]) == (2, 2)
    assert A == {"extra_fraud_caught": 1, "extra_good_blocked": 1, "extra_fraud_amount": 800.0}   # t2 | t4
    assert r["window"]["fraud"] == 3 and r["window"]["unseen_by_model"] is True
    assert {e["id"] for e in r["examples"]["good_blocked"]} == {"t4"}
    assert {e["id"] for e in r["examples"]["fraud_missed"]} == {"t3"}
    pats = {p["pattern"]: (p["rule"], p["model"]) for p in r["by_pattern"]}
    assert pats == {"account_takeover": (1, 1), "cnp_stealth": (1, 0), "card_testing": (0, 0)}


def test_any_match_and_choice_fields():
    from app.rules import tester
    rp = _replay()
    any_rule = tester.validate({"match": "any", "conditions": [
        {"field": "amount", "op": "<", "value": 5}, {"field": "category", "op": "in", "value": ["gift_cards"]}]})
    assert tester.evaluate(any_rule, 7, rp)["rule_results"]["fraud_caught"] == 2              # t3 (small), t2 (gift)
    not_rule = tester.validate({"match": "all", "conditions": [
        {"field": "channel", "op": "not_in", "value": ["online"]}]})
    r = tester.evaluate(not_rule, 7, rp)["rule_results"]
    assert (r["fraud_caught"], r["good_blocked"]) == (0, 2)                                    # t5, t6
    assert tester.evaluate(not_rule, 7, rp)["verdict"]["level"] == "bad"


def test_validation_rejects_bad_rules():
    from app.rules import tester
    for bad in [{"conditions": []}, {"conditions": [{"field": "salary", "op": ">", "value": 1}]},
                {"conditions": [{"field": "amount", "op": "~", "value": 1}]},
                {"conditions": [{"field": "amount", "op": ">", "value": "lots"}]},
                {"conditions": [{"field": "is_online", "op": "is", "value": "yes"}]},
                {"conditions": [{"field": "category", "op": "in", "value": ["casino"]}]},
                {"match": "some", "conditions": [{"field": "amount", "op": ">", "value": 1}]},
                {"conditions": [{"field": "amount", "op": ">", "value": 1}] * 11}]:
        with pytest.raises(tester.RuleError):
            tester.validate(bad)


def test_api_runs_saves_and_audits(client, analyst):
    auditor = login(client, "auditor")
    f = client.get("/api/rules/fields", headers=auditor).json()
    assert "amount" in f["fields"] and f["presets"]
    preset = f["presets"][1]                                   # card-testing burst
    assert client.post("/api/rules/test", headers=auditor, json={**preset, "window_days": 30}).status_code == 403
    assert client.post("/api/rules/test", headers=analyst, json={**preset, "window_days": 31}).status_code == 422
    r = client.post("/api/rules/test", headers=analyst, json={**preset, "window_days": 30})
    assert r.status_code == 200, r.text
    res = r.json()
    w, R = res["window"], res["rule_results"]
    assert w["transactions"] > 1000 and w["fraud"] > 0 and w["unseen_by_model"] is True
    assert R["fraud_caught"] + R["fraud_missed"] == w["fraud"]
    assert 0 <= R["good_blocked"] < w["transactions"]
    hist = client.get("/api/rules/tests", headers=auditor).json()
    assert hist[0]["id"] == res["id"] and hist[0]["name"] == preset["name"]
    again = client.get(f"/api/rules/tests/{res['id']}", headers=auditor).json()
    assert again["rule_results"] == R
    log = client.get("/api/audit", headers=login(client, "admin")).json()
    assert any(e["action"] == "rule.tested" for e in log)
    bad = client.post("/api/rules/test", headers=analyst, json={"conditions": [{"field": "nope", "op": ">", "value": 1}]})
    assert bad.status_code == 422
