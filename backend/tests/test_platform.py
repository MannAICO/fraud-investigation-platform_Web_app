"""Integration tests against PostgreSQL: auth and roles, full investigation flow, approval,
card blocking, audit log immutability and hash chain, checkpoint persistence, privacy."""

import json

import pytest
from sqlalchemy import select, text

from app.db.models import Card, Transaction
from app.db.session import SessionLocal, engine


def fraud_txn(pattern="card_testing"):
    db = SessionLocal()
    t, card = db.execute(select(Transaction, Card).join(Card, Card.id == Transaction.card_id)
                         .where(Transaction.fraud_pattern == pattern, Transaction.amount > 100)
                         .order_by(Transaction.ts.desc())).first()
    db.close()
    return card.customer_id, t.id


def test_health_and_auth(client, analyst):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/customers").status_code == 401
    assert client.post("/api/auth/login", json={"email": "analyst@demo.bank", "password": "nope"}).status_code == 401
    assert client.get("/api/auth/me", headers=analyst).json()["role"] == "analyst"


def test_roles_are_enforced(client, analyst, auditor):
    body = {"customer_id": "CUST-0001", "transaction_id": "TXN-000001", "complaint": "I was charged twice for this."}
    assert client.post("/api/disputes", json=body, headers=auditor).status_code == 403
    assert client.get("/api/audit", headers=analyst).status_code == 403
    assert client.get("/api/audit", headers=auditor).status_code == 200


def test_full_fraud_investigation_and_approval(client, analyst, auditor):
    cid, tid = fraud_txn()
    complaint = "Not me! My card 4111 1111 1111 1111 is in my wallet. Email me at test.person@example.com"
    r = client.post("/api/disputes", json={"customer_id": cid, "transaction_id": tid, "complaint": complaint}, headers=analyst)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "pending_approval"                      # every case waits for a human
    assert d["recommendation"] == "FRAUD_CONFIRMED"
    assert "[CARD]" in d["complaint_masked"] and "[EMAIL]" in d["complaint_masked"]
    assert all(e["intact"] for e in d["evidence"])
    assert d["report"]["grounding"]["hallucination_rate"] == 0
    assert [s["step"] for s in d["trace"]][-1] == "check_grounding"

    blob = json.dumps(d)
    assert "4111 1111" not in blob and "test.person@example.com" not in blob

    # approve -> card blocked, approval recorded, audit chain still valid
    inv = d["investigation_id"]
    r = client.post(f"/api/investigations/{inv}/decision", json={"approve": True, "note": "confirmed"}, headers=analyst)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved" and r.json()["approval"]["final_outcome"] == "FRAUD_CONFIRMED"
    assert r.json()["card_status_now"] == "blocked"                    # the case page shows the live status
    db = SessionLocal()
    assert db.execute(select(Card.status).join(Transaction, Transaction.card_id == Card.id).where(Transaction.id == tid)).scalar() == "blocked"
    db.close()
    assert client.post(f"/api/investigations/{inv}/decision", json={"approve": True}, headers=analyst).status_code == 409
    assert client.get("/api/audit/verify", headers=auditor).json()["valid"] is True


def test_rejection_records_analyst_outcome(client, analyst):
    db = SessionLocal()
    t, card = db.execute(select(Transaction, Card).join(Card, Card.id == Transaction.card_id)
                         .where(Transaction.is_fraud.is_(False), Transaction.amount > 50).order_by(Transaction.ts.desc())).first()
    db.close()
    d = client.post("/api/disputes", json={"customer_id": card.customer_id, "transaction_id": t.id,
                                           "complaint": "I was charged twice for this purchase."}, headers=analyst).json()
    inv = d["investigation_id"]
    assert client.post(f"/api/investigations/{inv}/decision", json={"approve": False}, headers=analyst).status_code == 422
    r = client.post(f"/api/investigations/{inv}/decision",
                    json={"approve": False, "final_outcome": "DECLINE", "note": "customer withdrew"}, headers=analyst).json()
    assert r["status"] == "rejected" and r["approval"]["final_outcome"] == "DECLINE"


def test_transaction_on_another_account_is_not_found(client, analyst):
    cid, tid = fraud_txn("account_takeover")
    other = "CUST-0001" if cid != "CUST-0001" else "CUST-0002"
    d = client.post("/api/disputes", json={"customer_id": other, "transaction_id": tid,
                                           "complaint": "I don't recognise this payment at all."}, headers=analyst).json()
    assert d["recommendation"] == "REQUEST_INFO"
    assert d["missing_info"][0]["item"] == "transaction_details"


def test_audit_log_is_append_only():
    with engine.connect() as c:
        with pytest.raises(Exception, match="append-only"):
            c.execute(text("UPDATE audit_log SET actor = 'tampered'"))
    with engine.connect() as c:
        with pytest.raises(Exception, match="append-only"):
            c.execute(text("DELETE FROM audit_log"))


def test_paused_case_survives_restart(client, analyst):
    """A new graph instance (as after a restart) still finds the paused case in PostgreSQL."""
    cid, tid = fraud_txn("stolen_card_pos")
    d = client.post("/api/disputes", json={"customer_id": cid, "transaction_id": tid,
                                           "complaint": "Someone used my card, this wasn't me."}, headers=analyst).json()
    import app.agents.graph as g
    g._graph = None                     # drop the compiled graph and its pool
    state = g.get_graph().get_state({"configurable": {"thread_id": d["investigation_id"]}})
    assert state.next == ("human_approval",)
    r = client.post(f"/api/investigations/{d['investigation_id']}/decision", json={"approve": True}, headers=analyst)
    assert r.json()["status"] == "approved"


def test_raw_complaint_never_stored_anywhere(client, analyst):
    cid, tid = fraud_txn("account_takeover")
    secret = "9988 7766 5544 3322"
    client.post("/api/disputes", json={"customer_id": cid, "transaction_id": tid,
                                       "complaint": f"Not my payment. Card {secret}"}, headers=analyst)
    with engine.connect() as c:
        for table in ("disputes", "evidence", "reports", "audit_log", "checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            dump = " ".join(str(r) for r in c.execute(text(f"SELECT * FROM {table}")))
            assert secret not in dump, table


def test_examples_metrics_and_policies(client, analyst):
    assert len(client.get("/api/examples", headers=analyst).json()) >= 5
    m = client.get("/api/metrics", headers=analyst).json()
    assert m["model"]["metrics"]["results"]["gradient_boosting"]["test"]["pr_auc"] > 0.8
    assert any(p["section_id"] == "FR-3" for p in client.get("/api/policies", headers=analyst).json())
