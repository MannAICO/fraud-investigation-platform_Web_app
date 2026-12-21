"""Virus scanning of uploads, SMS delivery through the Twilio API, and two-factor authentication."""

from __future__ import annotations

import base64
import json
import os
import socket
import socketserver
import struct
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import pyotp
import pytest
from sqlalchemy import select

from tests.conftest import login

EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


# --- virus scanning ------------------------------------------------------------------------------
class _FakeClamd(socketserver.BaseRequestHandler):
    """Speaks clamd's INSTREAM protocol; flags anything containing the EICAR string."""
    def handle(self):
        buf = b""
        while not buf.endswith(b"\0") or b"INSTREAM" not in buf:
            buf += self.request.recv(1)
        data = b""
        while True:
            n = struct.unpack("!L", self._read(4))[0]
            if n == 0:
                break
            data += self._read(n)
        self.request.sendall(b"stream: Eicar-Test-Signature FOUND\0" if EICAR in data else b"stream: OK\0")

    def _read(self, n):
        out = b""
        while len(out) < n:
            out += self.request.recv(n - len(out))
        return out


@pytest.fixture
def fake_clamd(monkeypatch):
    from app.config import settings
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _FakeClamd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(settings, "clamav_port", srv.server_address[1])
    monkeypatch.setattr(settings, "upload_scan", "required")
    yield
    srv.shutdown()


def test_pdf_active_content_blocked():
    from app.services import scanner
    scanner.check_pdf(b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj")                 # plain PDF passes
    for bad in (b"/OpenAction << /S /JavaScript /JS (app.alert(1)) >>", b"<< /S /Launch /F (cmd.exe) >>",
                b"<< /Type /EmbeddedFile >>", b"<< /S /#4A#61vaScript >>"):            # hex-escaped name too
        with pytest.raises(scanner.Infected):
            scanner.check_pdf(b"%PDF-1.4\n" + bad)
    scanner.check_pdf(b"%PDF-1.4\n<< /JSomethingElse 1 >>")                              # no false match


def test_clamd_protocol_with_fake_scanner(fake_clamd):
    from app.services import scanner
    assert scanner.scan(b"%PDF-1.4 clean", "application/pdf").status == "clean"
    with pytest.raises(scanner.Infected):
        scanner.scan(b"hello " + EICAR, "text/plain")


def test_required_scan_fails_closed(monkeypatch):
    from app.config import settings
    from app.services import scanner
    monkeypatch.setattr(settings, "clamav_host", "127.0.0.1")
    monkeypatch.setattr(settings, "clamav_port", 1)                 # nothing listening
    monkeypatch.setattr(settings, "upload_scan", "required")
    with pytest.raises(scanner.ScannerUnavailable):
        scanner.scan(b"%PDF-1.4 x", "application/pdf")
    monkeypatch.setattr(settings, "upload_scan", "auto")
    assert scanner.scan(b"%PDF-1.4 x", "application/pdf").status == "not_scanned"     # auto: allowed, marked


def _clamd_running() -> bool:
    host = os.environ.get("CLAMAV_TEST_HOST", "127.0.0.1")
    try:
        with socket.create_connection((host, 3310), timeout=1) as s:
            s.sendall(b"zPING\0")
            return s.recv(10).startswith(b"PONG")
    except OSError:
        return False


@pytest.mark.skipif(not _clamd_running(), reason="no clamd on port 3310")
def test_real_clamav_detects_eicar(monkeypatch):
    from app.config import settings
    from app.services import scanner
    monkeypatch.setattr(settings, "clamav_host", os.environ.get("CLAMAV_TEST_HOST", "127.0.0.1"))
    monkeypatch.setattr(settings, "clamav_port", 3310)
    monkeypatch.setattr(settings, "upload_scan", "required")
    assert scanner.scan(b"Receipt: 49.99 paid in full", "text/plain") == scanner.ScanResult("clean", "ClamAV")
    with pytest.raises(scanner.Infected, match="Eicar"):
        scanner.scan(EICAR, "text/plain")


def test_infected_upload_rejected_and_audited(client, analyst, fake_clamd):
    from app.db.models import AuditLog
    from app.db.session import session_scope
    ex = next(e for e in client.get("/api/examples", headers=analyst).json() if e["label"] == "Charged after cancelling")
    d = client.post("/api/disputes", headers=analyst, json={**ex, "complaint": "I cancelled but they still charged me."}).json()
    assert d["missing_info"][0]["item"] == "cancellation_proof"
    r = client.post(f"/api/disputes/{d['dispute_id']}/answers", headers=analyst,
                    data={"answers": json.dumps({"cancellation_proof": {"value": "Cancelled 1 Nov, ref AB-1"}}),
                          "file_items": json.dumps(["cancellation_proof"])},
                    files=[("files", ("email.txt", EICAR, "text/plain"))])
    assert r.status_code == 422 and "virus scanner" in r.json()["detail"]
    with session_scope() as db:
        last = db.execute(select(AuditLog).where(AuditLog.entity_id == d["dispute_id"])
                          .order_by(AuditLog.id.desc())).scalars().first()
        assert last.action == "attachment.rejected" and "Eicar" in last.details["reason"]
    # nothing was saved: the item is still open, and a clean file goes through and is marked scanned
    r = client.post(f"/api/disputes/{d['dispute_id']}/answers", headers=analyst,
                    data={"answers": json.dumps({"cancellation_proof": {"value": "Cancelled 1 Nov, ref AB-1"}}),
                          "file_items": json.dumps(["cancellation_proof"])},
                    files=[("files", ("email.txt", b"Your subscription is cancelled. Ref AB-1", "text/plain"))])
    assert r.status_code == 200, r.text
    new = client.get(f"/api/investigations/{r.json()['rerun_investigation_id']}", headers=analyst).json()
    assert new["attachments"][-1]["scan_status"] == "clean"
    assert client.get("/api/audit/verify", headers=login(client, "admin")).json()["valid"]


# --- SMS through Twilio --------------------------------------------------------------------------
class _FakeTwilio(BaseHTTPRequestHandler):
    requests: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        _FakeTwilio.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if body["To"][0] == "+15005550001":                    # Twilio's documented "invalid number" test case
            self._send(400, {"code": 21211, "message": "The 'To' number +15005550001 is not a valid phone number."})
        else:
            self._send(201, {"sid": "SM" + "a" * 32, "status": "queued", "to": body["To"][0]})

    def _send(self, code, obj):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def test_sms_sent_through_twilio_api(monkeypatch):
    from app.config import settings
    from app.db.models import Notification
    from app.db.session import session_scope
    from app.services import notifications as n
    srv = HTTPServer(("127.0.0.1", 0), _FakeTwilio)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _FakeTwilio.requests = []
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    for k, v in {"twilio_api_base": f"http://127.0.0.1:{srv.server_port}", "twilio_sid": "AC" + "1" * 32,
                 "twilio_token": "secret-token", "twilio_from": "+15005550006", "sms_redirect_to": "",
                 "demo_mode": False}.items():
        monkeypatch.setattr(settings, k, v)
    try:
        with session_scope() as db:
            db.add(Notification(channel="sms", to_address="+447700900123", subject="t", body="Card blocked", status="queued"))
            db.add(Notification(channel="sms", to_address="+15005550001", subject="t", body="x", status="queued"))
        n.dispatch_queued()
        ok, bad = _FakeTwilio.requests
        assert ok["path"] == f"/2010-04-01/Accounts/AC{'1' * 32}/Messages.json"
        assert base64.b64decode(ok["auth"].split()[1]).decode() == f"AC{'1' * 32}:secret-token"
        assert ok["body"] == {"To": ["+447700900123"], "From": ["+15005550006"], "Body": ["Card blocked"]}
        with session_scope() as db:
            rows = db.execute(select(Notification).where(Notification.channel == "sms")
                              .order_by(Notification.id.desc()).limit(2)).scalars().all()
            failed, sent = rows
            assert sent.status == "sent" and sent.error.startswith("Twilio SM")
            assert failed.status == "failed" and "21211" in failed.error
        # demo mode never texts the synthetic numbers
        monkeypatch.setattr(settings, "demo_mode", True)
        with session_scope() as db:
            db.add(Notification(channel="sms", to_address="+447700900999", subject="t", body="y", status="queued"))
        n.dispatch_queued()
        assert len(_FakeTwilio.requests) == 2
    finally:
        srv.shutdown()


# --- two-factor authentication -------------------------------------------------------------------
def _new_user(client, admin, role="analyst"):
    import re
    from tests.test_features import _latest_body
    email = f"mfa.{role}.{int(time.time() * 1000)}@demo.bank"
    assert client.post("/api/users", headers=admin, json={"name": "MFA Tester", "email": email, "role": role}).status_code == 200
    tok = re.search(r"token=([\w-]+)", _latest_body(email)).group(1)
    assert client.post("/api/auth/reset", json={"token": tok, "password": "MfaPassw0rd1"}).status_code == 200
    return email


def _next_code(secret: str) -> str:
    """A code for the next time step, so it is never the one just used."""
    return pyotp.TOTP(secret).at(int(time.time()) + 30)


def test_mfa_full_flow(client, admin):
    email = _new_user(client, admin)
    first = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
    s = {"Authorization": "Bearer " + first["token"]}
    setup = client.post("/api/auth/mfa/setup", headers=s, json={}).json()
    assert setup["otpauth_uri"].startswith("otpauth://totp/")
    assert client.post("/api/auth/mfa/enable", headers=s, json={"code": "000000"}).status_code == 422
    codes = client.post("/api/auth/mfa/enable", headers=s, json={"code": pyotp.TOTP(setup["secret"]).now()}).json()["recovery_codes"]
    assert len(codes) == 8
    # the secret is stored encrypted, recovery codes hashed
    from app.db.models import User
    from app.db.session import session_scope
    with session_scope() as db:
        u = db.execute(select(User).where(User.email == email)).scalar_one()
        assert setup["secret"] not in (u.mfa_secret_enc or "") and codes[0] not in json.dumps(u.mfa_recovery)
    # password alone no longer signs in
    step1 = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
    assert step1["mfa_required"] and "token" not in step1
    half = {"Authorization": "Bearer " + step1["mfa_token"]}
    assert client.get("/api/disputes", headers=half).status_code == 401           # half-done sign-in is not a session
    code = _next_code(setup["secret"])
    ok = client.post("/api/auth/mfa/verify", json={"mfa_token": step1["mfa_token"], "code": code})
    assert ok.status_code == 200 and client.get("/api/disputes", headers={"Authorization": "Bearer " + ok.json()["token"]}).status_code == 200
    # the same code can't be used twice
    again = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
    assert client.post("/api/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": code}).status_code == 401
    # recovery code works once
    r = client.post("/api/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": codes[0].upper()})
    assert r.status_code == 200 and r.json()["recovery_codes_left"] == 7
    again = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
    assert client.post("/api/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": codes[0]}).status_code == 401
    # wrong codes lock the account like wrong passwords
    for _ in range(5):
        client.post("/api/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": "123456"})
    locked = client.post("/api/auth/mfa/verify", json={"mfa_token": again["mfa_token"], "code": _next_code(setup["secret"])})
    assert locked.status_code == 401 and "Too many" in locked.json()["detail"]


def test_mfa_required_role_must_set_up(client, admin, monkeypatch):
    from app.config import settings
    email = _new_user(client, admin, "auditor")
    monkeypatch.setattr(settings, "mfa_required_roles", {"auditor"})
    r = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
    assert r["mfa_setup_required"] and "token" not in r
    assert client.get("/api/audit", headers={"Authorization": "Bearer " + r["mfa_token"]}).status_code == 401
    setup = client.post("/api/auth/mfa/setup", json={"mfa_token": r["mfa_token"]}).json()
    done = client.post("/api/auth/mfa/enable", json={"mfa_token": r["mfa_token"], "code": pyotp.TOTP(setup["secret"]).now()}).json()
    assert done["token"] and len(done["recovery_codes"]) == 8 and done["user"]["mfa_enabled"]
    h = {"Authorization": "Bearer " + done["token"]}
    # can't switch it off while the role requires it
    assert client.post("/api/auth/mfa/disable", headers=h, json={"password": "MfaPassw0rd1", "code": "x"}).status_code == 422
    # a setup token can't be used as a sign-in code token, or the other way round
    assert client.post("/api/auth/mfa/verify", json={"mfa_token": r["mfa_token"], "code": "123456"}).status_code == 401
    # admin resets it (lost phone): next sign-in asks for setup again
    uid = client.get(f"/api/users?q={email}", headers=admin).json()[0]["id"]
    assert client.post(f"/api/users/{uid}/mfa-reset", headers=admin).json()["mfa_enabled"] is False
    assert client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()["mfa_setup_required"]


def test_mfa_optional_disable(client, admin):
    email = _new_user(client, admin, "analyst")
    tok = client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    secret = client.post("/api/auth/mfa/setup", headers=h, json={}).json()["secret"]
    client.post("/api/auth/mfa/enable", headers=h, json={"code": pyotp.TOTP(secret).now()})
    assert client.post("/api/auth/mfa/disable", headers=h, json={"password": "wrong", "code": _next_code(secret)}).status_code == 422
    assert client.post("/api/auth/mfa/disable", headers=h, json={"password": "MfaPassw0rd1", "code": _next_code(secret)}).status_code == 200
    assert "token" in client.post("/api/auth/login", json={"email": email, "password": "MfaPassw0rd1"}).json()
