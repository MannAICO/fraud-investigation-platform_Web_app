"""MCP server: key authentication, the tool list, PII masking, and human-in-the-loop (suggest, never decide)."""

import json

import pytest
from sqlalchemy import func, select

from tests.conftest import login

H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", "MCP-Protocol-Version": "2025-06-18"}


@pytest.fixture(autouse=True)
def _fresh_keys(database):
    """Keys persist in the test database between runs; start each test with none active."""
    from sqlalchemy import update
    from app.db.models import McpKey
    from app.db.session import session_scope
    with session_scope() as db:
        db.execute(update(McpKey).where(McpKey.revoked_at.is_(None)).values(revoked_at=func.now()))


def _key(client, headers, name="test") -> str:
    r = client.post("/api/mcp/keys", json={"name": name}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["key"]


def _rpc(client, key, method, params=None, id_=1):
    r = client.post("/mcp", headers={**H, "Authorization": f"Bearer {key}"},
                    json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})
    return r


def _call(client, key, tool, **args):
    r = _rpc(client, key, "tools/call", {"name": tool, "arguments": args})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    if res.get("isError"):
        return None, res["content"][0]["text"]
    assert len(res["content"]) == 1
    return json.loads(res["content"][0]["text"]), None


def _pending(client, key):
    out, _ = _call(client, key, "list_cases", status="pending_approval", limit=50)
    cases = out["cases"]
    assert len(cases) == out["count"] > 1, "demo data should have cases waiting for approval"
    return cases


def test_requires_a_valid_key(client, analyst):
    assert client.post("/mcp", headers=H, json={}).status_code == 401
    assert _rpc(client, "fipk_not-a-real-key", "tools/list").status_code == 401
    key = _key(client, analyst, "to revoke")
    assert _rpc(client, key, "tools/list").status_code == 200
    kid = next(k["id"] for k in client.get("/api/mcp/keys", headers=analyst).json()["keys"] if k["prefix"] == key[:12])
    assert client.delete(f"/api/mcp/keys/{kid}", headers=analyst).json()["revoked"] is True
    assert _rpc(client, key, "tools/list").status_code == 401
    # customers can't create keys; other users can't revoke your key
    cust = login(client, "customer")
    assert client.post("/api/mcp/keys", json={"name": "x"}, headers=cust).status_code == 403
    # at most 5 active keys per person
    for i in range(5):
        _key(client, analyst, f"k{i}")
    assert client.post("/api/mcp/keys", json={"name": "one too many"}, headers=analyst).status_code == 409


def test_no_tool_can_decide(client, analyst):
    key = _key(client, analyst)
    tools = {t["name"] for t in _rpc(client, key, "tools/list").json()["result"]["tools"]}
    assert tools == {"list_cases", "get_case", "search_policies", "get_platform_stats", "suggest_decision"}
    assert not any(w in t for t in tools for w in ("approve", "reject", "block", "refund", "decide"))


def test_case_is_masked_and_audited(client, analyst, auditor):
    from app.db.models import AuditLog, Customer, Dispute
    from app.db.session import session_scope
    key = _key(client, analyst)
    case_id = _pending(client, key)[0]["case_id"]
    case, err = _call(client, key, "get_case", case_id=case_id)
    assert err is None and case["case_id"] == case_id and case["can_be_decided"] is True
    with session_scope() as db:
        cust = db.execute(select(Customer).join(Dispute, Dispute.customer_id == Customer.id)
                          .where(Dispute.id == case_id)).scalar_one()
        text = json.dumps(case)
        assert cust.full_name not in text and cust.email not in text
        assert db.execute(select(AuditLog).where(AuditLog.action == "mcp.case_viewed",
                                                 AuditLog.entity_id == case["investigation_id"])).first()
    policies, _ = _call(client, key, "search_policies", query="unrecognised card payment fraud")
    assert policies["results"] and policies["results"][0]["section_id"]


def test_suggestion_changes_nothing_until_an_analyst_decides(client, analyst):
    from app.db.models import AuditLog
    from app.db.session import session_scope
    key = _key(client, analyst)
    case = _pending(client, key)[-1]
    inv_id = case["investigation_id"]
    before = client.get(f"/api/investigations/{inv_id}", headers=analyst).json()

    _, err = _call(client, key, "suggest_decision", investigation_id=inv_id, agree_with_recommendation=False,
                   reasoning="I think the evidence points elsewhere.")
    assert err and "different suggested_outcome" in err
    other = "DECLINE" if case["recommendation"] != "DECLINE" else "REFUND"
    res, err = _call(client, key, "suggest_decision", investigation_id=inv_id, agree_with_recommendation=False,
                     suggested_outcome=other, reasoning="Merchant evidence E2 shows the customer used the service.")
    assert err is None and res["saved"] is True and res["suggested_outcome"] == other

    after = client.get(f"/api/investigations/{inv_id}", headers=analyst).json()
    assert after["status"] == "pending_approval" and after["approval"] is None
    assert after["card_status_now"] == before["card_status_now"]
    assert after["ai_suggestions"][-1]["outcome"] == other and after["ai_suggestions"][-1]["key_name"] == "test"
    with session_scope() as db:
        assert db.execute(select(AuditLog).where(AuditLog.action == "mcp.suggested", AuditLog.entity_id == inv_id)).first()
    assert client.get("/api/audit/verify", headers=login(client, "admin")).json()["valid"] is True


def test_auditor_keys_are_read_only(client, auditor):
    key = _key(client, auditor)
    case = _pending(client, key)[0]
    _, err = _call(client, key, "suggest_decision", investigation_id=case["investigation_id"],
                   agree_with_recommendation=True, reasoning="Looks right to me based on the evidence.")
    assert err and "read-only" in err
