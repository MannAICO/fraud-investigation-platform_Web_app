"""Unit tests: PII masking, grounding checker, rules engine, passwords."""

import random

from app.agents.rules import decide
from app.reports import grounding
from app.security.auth import hash_password, verify_password
from app.security.pii import contains_pii, mask_pii


def test_pii_masks_card_email_phone_and_name():
    text = "I'm Priya Patel, card 4111 1111 1111 1111, email priya@example.com, phone +44 7700 965461."
    masked, counts = mask_pii(text, ["Priya Patel"])
    assert not contains_pii(masked, ["Priya Patel"])
    assert counts == {"email": 1, "card": 1, "phone": 1, "name": 1}


def test_pii_ignores_ids_amounts_and_dates():
    text = "TXN-000123456789 on 2026-12-07 for 1,060.63 with model fraud-gr-202612191855 and device DEV-X76280"
    assert mask_pii(text, ["Dev Rao"])[0] == text
    assert not contains_pii(text, ["Dev Rao"])


EV = {"E1": {"amount": 1060.63, "date": "2026-12-07", "id": "TXN-053273"}, "E2": {"probability": 0.9804, "threshold": 0.9016}}
POL = {"FR-3": "When the model score is at or above the threshold...", "DP-2": "within 120 days"}


def test_grounding_accepts_supported_claims_with_rounding():
    claims = [{"text": "Transaction TXN-053273 was 1060.63 on 2026-12-07.", "evidence_ids": ["E1"]},
              {"text": "The model scored 0.980 against a threshold of 0.902 (98.0%).", "evidence_ids": ["E2"], "policy_ids": ["FR-3"]},
              {"text": "Disputes must be raised within 120 days.", "policy_ids": ["DP-2"]}]
    g = grounding.check(claims, EV, POL)
    assert g["hallucination_rate"] == 0, g


def test_grounding_rejects_each_kind_of_hallucination():
    claims = [{"text": "The amount was 1500.00.", "evidence_ids": ["E1"]},          # wrong number
              {"text": "It happened on 2026-11-01.", "evidence_ids": ["E1"]},       # wrong date
              {"text": "Linked to TXN-999999.", "evidence_ids": ["E1"]},            # wrong id
              {"text": "The customer is reliable.", "evidence_ids": []},           # no citation
              {"text": "See the merchant file.", "evidence_ids": ["E7"]}]           # unknown citation
    g = grounding.check(claims, EV, POL)
    assert g["supported_claims"] == 0 and g["total_claims"] == 5


def test_fault_injection_is_always_caught():
    claims = [{"text": "Transaction TXN-053273 was 1060.63.", "evidence_ids": ["E1"]}]
    faulty, planted = grounding.inject_faults(claims, random.Random(0))
    flagged = {i["claim"] - 1 for i in grounding.check(faulty, EV, POL)["issues"]}
    assert set(planted) <= flagged


TXN = {"id": "TXN-1", "amount": 600.0, "age_days": 10, "is_recurring": False}
ML_HIGH = {"available": True, "flagged": True, "probability": 0.98, "threshold": 0.9}
ML_LOW = {"available": True, "flagged": False, "probability": 0.05, "threshold": 0.9}


def facts(reason, **kw):
    base = {"reason": reason, "cancellation_evidence": False, "contacted_merchant": False, "expected_amount": None,
            "card_possession": "unknown"}
    return {**base, **kw}


def test_rules_fraud_needs_possession_and_declaration():
    out = decide(facts("unrecognized_transaction"), TXN, ML_HIGH, {"episode_total": 600.0, "findings": []})
    assert out.recommendation == "FRAUD_CONFIRMED"
    assert {m.item for m in out.missing} == {"card_possession_status", "fraud_declaration"}


def test_rules_strong_pattern_overrides_low_score():
    p = {"findings": [{"pattern": "card_testing"}], "episode_total": 50.0, "prior_at_merchant": 0}
    assert decide(facts("unrecognized_transaction", card_possession="in_possession"), TXN, ML_LOW, p).recommendation == "FRAUD_CONFIRMED"


def test_rules_low_risk_known_merchant_is_merchant_dispute():
    p = {"findings": [{"pattern": "unusual_amount"}], "prior_at_merchant": 5}
    assert decide(facts("unrecognized_transaction"), TXN, ML_LOW, p).recommendation == "MERCHANT_DISPUTE"


def test_rules_window_duplicate_and_missing_txn():
    assert decide(facts("duplicate_charge"), {**TXN, "age_days": 200}, None, None).recommendation == "DECLINE"
    assert decide(facts("duplicate_charge"), TXN, None, {"duplicate_match": {"id": "TXN-2"}}).recommendation == "REFUND"
    assert decide(facts("duplicate_charge"), None, None, None).missing[0].item == "transaction_details"


def test_password_hashing():
    h = hash_password("s3cret!")
    assert verify_password("s3cret!", h) and not verify_password("wrong", h)
    assert h != hash_password("s3cret!")   # salted


def test_an_evidence_fingerprint_is_not_a_phone_number():
    from app.security.pii import contains_pii
    row = "| E1 | Customer statement | dispute:DSP-1 | `{}` |"
    assert not contains_pii(row.format("904566123456…"))          # the start of a SHA-256 can be digits only
    assert contains_pii(row.format("919320089998"))                # a phone number there is still found
    assert contains_pii("Call me on +91 9320089998. `904566123456…`")
