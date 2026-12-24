"""Customer portal, uploads, follow-up re-runs, notifications (incl. real SMTP delivery), user management,
password reset, lockout, and the OpenAI code path against a local fake OpenAI server."""

from __future__ import annotations

import json
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import select

from tests.conftest import login


def _customer(client):
    return login(client, "customer")


def _latest_body(to: str) -> str:
    from app.db.models import Notification
    from app.db.session import session_scope
    with session_scope() as db:
        return db.execute(select(Notification.body).where(Notification.to_address == to)
                          .order_by(Notification.id.desc())).scalars().first()


# --- customer portal ---------------------------------------------------------------------------
def test_customer_sees_only_their_data(client, analyst):
    cu = _customer(client)
    me = client.get("/api/portal/me", headers=cu).json()
    assert me["customer_id"].startswith("CUST-")
    assert client.get("/api/disputes", headers=cu).status_code == 403            # staff list
    assert client.get("/api/customers", headers=cu).status_code == 403
    assert client.get("/api/portal/me", headers=analyst).status_code == 403       # staff can't use portal
    other = client.get("/api/disputes", headers=analyst).json()
    foreign = next(d for d in other if d["customer_id"] != me["customer_id"])
    assert client.get(f"/api/portal/disputes/{foreign['dispute_id']}", headers=cu).status_code == 404


def test_portal_hides_internal_fields(client):
    cu = _customer(client)
    d = client.get("/api/portal/disputes", headers=cu).json()[0]
    detail = client.get(f"/api/portal/disputes/{d['dispute_id']}", headers=cu).json()
    text = json.dumps(detail)
    for internal in ("fraud_score", "evidence", "model_version", "explanation", "trace"):
        assert internal not in text


def test_followup_answer_reruns_and_closes_loop(client, analyst):
    """Seeded demo case: analyst asked the customer to check with family (FR-5.2). The customer answers in the
    portal with a file; the investigation re-runs automatically (DP-7); the analyst approves; the customer is told."""
    cu = _customer(client)
    waiting = [d for d in client.get("/api/portal/disputes", headers=cu).json() if d["status"] == "awaiting_customer"]
    assert waiting, "demo seed should leave one case waiting for the customer"
    did = waiting[0]["dispute_id"]
    r = client.post(f"/api/portal/disputes/{did}/answers", headers=cu,
                    data={"answers": json.dumps({"purchase_confirmation": {"value": "not_recognised",
                                                                           "note": "Checked with family, call 07700 900123"}}),
                          "file_items": json.dumps(["purchase_confirmation"])},
                    files=[("files", ("note.txt", b"We never used this shop.", "text/plain"))])
    assert r.status_code == 200, r.text
    inv2 = r.json()["rerun_investigation_id"]
    det = client.get(f"/api/investigations/{inv2}", headers=analyst).json()
    assert det["run_number"] == 2 and det["recommendation"] == "MERCHANT_DISPUTE" and det["policy_section"] == "FR-5"
    assert "[PHONE]" in det["supplied"]["purchase_confirmation"]["note"]                 # PII masked
    assert det["report"]["grounding_score"] == 1.0
    assert any(e["type"] == "customer_supplied_info" for e in det["evidence"])
    assert [r["status"] for r in det["runs"]] == ["approved", "pending_approval"]
    att = det["attachments"][0]
    assert att["content_type"] == "text/plain" and len(att["sha256"]) == 64
    dl = client.get(f"/api/attachments/{att['id']}", headers=analyst)
    assert dl.content == b"We never used this shop." and "attachment;" in dl.headers["content-disposition"]
    # the old run can no longer be decided
    assert client.post(f"/api/investigations/{det['runs'][0]['investigation_id']}/decision", headers=analyst,
                       json={"approve": True}).status_code == 409
    r = client.post(f"/api/investigations/{inv2}/decision", headers=analyst, json={"approve": True})
    assert r.json()["final_outcome"] == "MERCHANT_DISPUTE" and r.json()["dispute_status"] == "closed"
    assert r.json()["card_status_now"] == "active"                    # merchant dispute doesn't block the card
    portal = client.get(f"/api/portal/disputes/{did}", headers=cu).json()
    assert portal["status"] == "closed" and portal["outcome"] == "MERCHANT_DISPUTE"
    subjects = [n["subject"] for n in client.get("/api/notifications", headers=cu).json()["items"]]
    assert any(s.startswith("Update on your dispute") for s in subjects)
    # closed: no more answers
    assert client.post(f"/api/portal/disputes/{did}/answers", headers=cu, data={"answers": "{}"}).status_code == 409


def test_portal_dispute_with_upload_validation(client, analyst):
    cu = _customer(client)
    txs = client.get("/api/portal/transactions", headers=cu).json()
    t = next(x for x in txs if not x["disputed"] and x["can_dispute"] and x["channel"] == "pos")
    r = client.post("/api/portal/disputes", headers=cu,
                    json={"transaction_id": t["id"], "complaint": "I was charged twice, card 4111 1111 1111 1111"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "[CARD]" in body["complaint"] and "4111" not in body["complaint"]
    assert client.post("/api/portal/disputes", headers=cu,
                       json={"transaction_id": t["id"], "complaint": "same thing again please"}).status_code == 409
    did = body["dispute_id"]
    items = [i["item"] for i in body["items"]]
    if "both_charges_statement" not in items:
        pytest.skip("synthetic transaction happened to have a real duplicate")
    bad = client.post(f"/api/portal/disputes/{did}/answers", headers=cu,
                      data={"answers": "{}", "file_items": json.dumps(["both_charges_statement"])},
                      files=[("files", ("statement.pdf", b"MZ\x90\x00 not really a pdf", "application/pdf"))])
    assert bad.status_code == 422
    big = client.post(f"/api/portal/disputes/{did}/answers", headers=cu,
                      data={"answers": "{}", "file_items": json.dumps(["both_charges_statement"])},
                      files=[("files", ("big.pdf", b"%PDF-" + b"0" * (6 * 1024 * 1024), "application/pdf"))])
    assert big.status_code == 422 and "MB" in big.json()["detail"]
    ok = client.post(f"/api/portal/disputes/{did}/answers", headers=cu,
                     data={"answers": "{}", "file_items": json.dumps(["both_charges_statement"])},
                     files=[("files", ("../../etc/statement.pdf", b"%PDF-1.4 both charges", "application/pdf"))])
    assert ok.status_code == 200, ok.text
    det = client.get(f"/api/investigations/{ok.json()['rerun_investigation_id']}", headers=analyst).json()
    assert det["recommendation"] == "MERCHANT_DISPUTE" and det["policy_section"] == "DUP-2"
    assert det["attachments"][-1]["filename"] == "statement.pdf"                 # path stripped


def test_staff_can_record_answer_and_rerun(client, analyst):
    examples = client.get("/api/examples", headers=analyst).json()
    sub = next(e for e in examples if e["label"] == "Forgotten purchase")
    r = client.post("/api/disputes", headers=analyst, json={**sub, "complaint": "I don't recognise this charge at all."})
    did, inv = r.json()["dispute_id"], r.json()["investigation_id"]
    assert r.json()["missing_info"][0]["item"] == "purchase_confirmation"
    assert client.post(f"/api/disputes/{did}/rerun", headers=analyst).status_code == 409    # nothing received yet
    r = client.post(f"/api/disputes/{did}/answers", headers=analyst,
                    data={"answers": json.dumps({"purchase_confirmation": {"value": "recognised", "note": "Customer phoned"}})})
    new = client.get(f"/api/investigations/{r.json()['rerun_investigation_id']}", headers=analyst).json()
    assert new["recommendation"] == "DECLINE" and new["policy_section"] == "FR-5"
    assert client.get(f"/api/investigations/{inv}", headers=analyst).json()["status"] == "superseded"


def test_queue_shows_latest_run_only(client, analyst):
    rows = client.get("/api/disputes?limit=500", headers=analyst).json()
    assert len({r["dispute_id"] for r in rows}) == len(rows)
    assert all(r["status"] != "superseded" for r in rows)


# --- notifications -------------------------------------------------------------------------------
class _Sink:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append((envelope.rcpt_tos, envelope.content.decode()))
        return "250 OK"


def test_email_delivered_over_smtp(monkeypatch):
    """Real SMTP round trip to a local server. Reserved domains are never sent unless redirected."""
    from aiosmtpd.controller import Controller
    from app.config import settings
    from app.db.models import Notification
    from app.db.session import session_scope
    from app.services import notifications as n
    sink = _Sink()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    ctl = Controller(sink, hostname="127.0.0.1", port=port)
    ctl.start()
    try:
        monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
        monkeypatch.setattr(settings, "smtp_port", port)
        monkeypatch.setattr(settings, "smtp_tls", "none")
        with session_scope() as db:
            n.to_address(db, "real.person@bank-demo.io", "Hello", "Body text", link="/portal")
            n.to_address(db, "someone@example.com", "Hello", "Body text")
        n.dispatch_queued()
        assert sink.messages and sink.messages[0][0] == ["real.person@bank-demo.io"]
        assert "Body text" in sink.messages[0][1] and "/portal" in sink.messages[0][1]
        with session_scope() as db:
            rows = db.execute(select(Notification).order_by(Notification.id.desc()).limit(2)).scalars().all()
            assert {r.status for r in rows} == {"sent", "logged"}
        monkeypatch.setattr(settings, "email_redirect_to", "demo.inbox@bank-demo.io")
        with session_scope() as db:
            n.to_address(db, "someone@example.com", "Redirected", "x")
        n.dispatch_queued()
        assert sink.messages[-1][0] == ["demo.inbox@bank-demo.io"]
    finally:
        ctl.stop()


def test_failed_send_never_breaks(monkeypatch):
    from app.config import settings
    from app.db.models import Notification
    from app.db.session import session_scope
    from app.services import notifications as n
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 1)              # nothing listens here
    monkeypatch.setattr(settings, "smtp_tls", "none")
    with session_scope() as db:
        n.to_address(db, "a@bank-demo.io", "x", "y")
    n.dispatch_queued()
    with session_scope() as db:
        last = db.execute(select(Notification).order_by(Notification.id.desc())).scalars().first()
        assert last.status == "failed" and last.error


def test_outbox_admin_only_and_hides_links_when_sent(client, analyst, admin):
    assert client.get("/api/outbox", headers=analyst).status_code == 403
    ob = client.get("/api/outbox", headers=admin).json()
    assert ob["messages"] and all("***" in m["to"] for m in ob["messages"])


# --- accounts ------------------------------------------------------------------------------------
def test_user_lifecycle_activation_reset_lockout(client, admin, analyst):
    assert client.get("/api/users", headers=analyst).status_code == 403
    r = client.post("/api/users", headers=admin, json={"name": "Test Analyst", "email": "t.analyst@demo.bank", "role": "analyst"})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert client.post("/api/users", headers=admin, json={"name": "Dup", "email": "T.Analyst@demo.bank",
                                                           "role": "analyst"}).status_code == 422
    tok = re.search(r"token=([\w-]+)", _latest_body("t.analyst@demo.bank")).group(1)
    assert client.post("/api/auth/reset", json={"token": tok, "password": "short"}).status_code == 422
    assert client.post("/api/auth/reset", json={"token": tok, "password": "Str0ngPassword"}).status_code == 200
    assert client.post("/api/auth/reset", json={"token": tok, "password": "Str0ngPassword2"}).status_code == 422   # one use
    assert client.post("/api/auth/login", json={"email": "t.analyst@demo.bank", "password": "Str0ngPassword"}).status_code == 200
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "t.analyst@demo.bank", "password": "wrong-password"})
    locked = client.post("/api/auth/login", json={"email": "t.analyst@demo.bank", "password": "Str0ngPassword"})
    assert locked.status_code == 401 and "Too many" in locked.json()["detail"]
    # forgot password unlocks via a new password
    assert client.post("/api/auth/forgot", json={"email": "t.analyst@demo.bank"}).json()["ok"]
    tok2 = re.search(r"token=([\w-]+)", _latest_body("t.analyst@demo.bank")).group(1)
    assert client.post("/api/auth/reset", json={"token": tok2, "password": "An0therPassword"}).status_code == 200
    h = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": "t.analyst@demo.bank",
                                                                         "password": "An0therPassword"}).json()["token"]}
    assert client.post("/api/auth/change-password", headers=h, json={"current_password": "nope", "new_password": "Whatever123"}).status_code == 422
    assert client.post("/api/auth/change-password", headers=h, json={"current_password": "An0therPassword",
                                                                   "new_password": "Thi3dPassword"}).status_code == 200
    # admin disables: token stops working immediately
    assert client.patch(f"/api/users/{uid}", headers=admin, json={"active": False}).json()["active"] is False
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_admin_guards(client, admin):
    assert client.patch("/api/users/USR-003", headers=admin, json={"active": False}).status_code == 422
    assert client.patch("/api/users/USR-003", headers=admin, json={"role": "analyst"}).status_code == 422
    r = client.post("/api/users", headers=admin, json={"name": "No Link", "email": "nolink@demo.bank", "role": "customer"})
    assert r.status_code == 422


def test_unknown_emails_get_same_answer(client):
    a = client.post("/api/auth/forgot", json={"email": "nobody@nowhere.test"}).json()
    b = client.post("/api/auth/forgot", json={"email": "analyst@demo.bank"}).json()
    assert a == b
    c = client.post("/api/auth/activate", json={"customer_id": "CUST-0002", "email": "wrong@x.test"}).json()
    assert c["ok"]


def test_customer_self_activation(client):
    from app.db.models import Customer, User
    from app.db.session import session_scope
    with session_scope() as db:
        taken = set(db.execute(select(User.customer_id).where(User.customer_id.isnot(None))).scalars())
        cust = db.execute(select(Customer).where(Customer.id.notin_(taken)).limit(1)).scalar_one()
        cid, email = cust.id, cust.email
    client.post("/api/auth/activate", json={"customer_id": cid.lower(), "email": email.upper()})
    tok = re.search(r"token=([\w-]+)", _latest_body(email.lower())).group(1)
    assert client.post("/api/auth/reset", json={"token": tok, "password": "Cust0merPass"}).status_code == 200
    h = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": email, "password": "Cust0merPass"}).json()["token"]}
    assert client.get("/api/portal/me", headers=h).json()["customer_id"] == cid


def test_config_endpoint_is_public(client):
    c = client.get("/api/config").json()
    assert c["demo_mode"] is True and "openai_api_key" not in json.dumps(c)


# --- OpenAI mode (real langchain-openai client, local fake server) -----------------------------
class _FakeOpenAI(BaseHTTPRequestHandler):
    calls: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeOpenAI.calls.append(body)
        if self.path.endswith("/embeddings"):
            data = [{"object": "embedding", "index": i, "embedding": [0.1] * 8} for i, _ in enumerate(body["input"])]
            return self._send({"object": "list", "data": data, "model": body["model"],
                               "usage": {"prompt_tokens": 1, "total_tokens": 1}})
        rf = json.dumps(body.get("response_format") or body.get("tools") or {})
        prompt = json.dumps(body["messages"])
        if "ComplaintFacts" in rf:
            content = {"reason": "duplicate_charge", "confidence": 0.93, "cancellation_evidence": False,
                       "contacted_merchant": False, "expected_amount": None, "card_possession": "unknown",
                       "rationale": "Customer says they were charged twice."}
        elif "previous draft had unsupported claims" in prompt:
            content = {"claims": [{"text": "The customer reports a duplicate charge.", "evidence_ids": ["E1"],
                                   "policy_ids": [], "section": "Summary"},
                                  {"text": "An analyst must approve the outcome before any action is taken.",
                                   "evidence_ids": ["E1"], "policy_ids": ["DP-5"], "section": "Approval"}]}
        else:   # first draft invents an amount: the grounding checker must catch it
            content = {"claims": [{"text": "The customer was charged 9999.99 twice.", "evidence_ids": ["E1"],
                                   "policy_ids": [], "section": "Summary"}]}
        self._send({"id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": json.dumps(content), "refusal": None}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    def _send(self, obj):
        raw = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def fake_openai(monkeypatch):
    from app.config import settings
    srv = HTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _FakeOpenAI.calls = []
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    monkeypatch.setattr(settings, "openai_base_url", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    yield _FakeOpenAI
    srv.shutdown()


def test_openai_mode_end_to_end(client, analyst, fake_openai):
    ex = next(e for e in client.get("/api/examples", headers=analyst).json() if e["label"] == "Duplicate charge")
    r = client.post("/api/disputes", headers=analyst, json={**ex, "complaint": "This payment was taken two times."})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["llm_mode"] == "openai"
    statement = next(e for e in d["evidence"] if e["type"] == "customer_statement")
    assert statement["content"]["extracted"]["source"] == "openai"           # LLM understanding used
    rep = d["report"]
    assert rep["model"] != "template" and rep["grounding"]["attempts"] == 2   # first draft rejected, retry passed
    assert rep["grounding_score"] == 1.0
    assert len(fake_openai.calls) == 3                                        # understand + 2 report drafts
    assert all("Bearer" not in json.dumps(c) for c in fake_openai.calls)


def test_openai_failure_falls_back(client, analyst, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    monkeypatch.setattr(settings, "openai_base_url", "http://127.0.0.1:1/v1")     # unreachable
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    ex = next(e for e in client.get("/api/examples", headers=analyst).json() if e["label"] == "Duplicate charge")
    d = client.post("/api/disputes", headers=analyst, json={**ex, "complaint": "I was charged twice for this."}).json()
    st = next(e for e in d["evidence"] if e["type"] == "customer_statement")["content"]["extracted"]
    assert st["source"].startswith("offline")                                 # fell back
    assert d["report"]["model"] == "template" and d["report"]["grounding_score"] == 1.0
    assert d["recommendation"] == "REFUND"


def test_openai_embeddings_client(fake_openai):
    from app.rag.embeddings import OpenAIEmbedder
    vecs = OpenAIEmbedder().embed(["policy one", "policy two"])
    assert len(vecs) == 2 and len(vecs[0]) == 8
