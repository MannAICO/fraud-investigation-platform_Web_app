"""Notifications to customers and staff.

Every message is written to the notifications table first (the outbox), then delivered:
- in_app: shown in the app; nothing to send.
- email:  sent through SMTP when SMTP_HOST is set, otherwise kept with status "logged".
- sms:    sent through Twilio when TWILIO_* is set, otherwise kept with status "logged".

Reserved test domains (example.com, .test, ...) and the demo logins (@demo.bank) are never emailed, so the synthetic customers can't
reach a real inbox. For a demo, EMAIL_REDIRECT_TO / SMS_REDIRECT_TO send everything to one address.
"""

from __future__ import annotations

import base64
import json
import logging
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db.models import Customer, Notification, User
from ..db.session import session_scope

log = logging.getLogger(__name__)
RESERVED = ("example.com", "example.org", "example.net", "demo.bank")   # demo.bank: the demo logins
RESERVED_TLDS = (".test", ".example", ".invalid", ".localhost")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _reserved(address: str) -> bool:
    domain = address.rpartition("@")[2].lower()
    return domain in RESERVED or domain.endswith(RESERVED_TLDS) or any(domain.endswith("." + r) for r in RESERVED)


def mask_address(addr: Optional[str]) -> str:
    if not addr:
        return ""
    if "@" in addr:
        name, _, dom = addr.partition("@")
        return f"{name[:2]}***@{dom}"
    return "***" + addr[-4:]


# --- creating messages ---------------------------------------------------------------------------
def to_user(db: Session, user_id: str, subject: str, body: str, dispute_id: str | None = None,
            link: str | None = None, email: bool = False) -> None:
    db.add(Notification(user_id=user_id, channel="in_app", subject=subject, body=body, dispute_id=dispute_id,
                        link=link, status="sent", sent_at=_now()))
    if email:
        u = db.get(User, user_id)
        if u:
            db.add(Notification(channel="email", to_address=u.email, subject=subject, body=_with_link(body, link),
                                dispute_id=dispute_id, link=link, status="queued"))


def to_role(db: Session, role: str, subject: str, body: str, dispute_id: str | None = None, link: str | None = None) -> None:
    """One in-app message per active user with that role (admins included), so each has their own read state."""
    users = db.execute(select(User.id).where(User.active.is_(True), User.role.in_([role, "admin"]))).scalars().all()
    for uid in users:
        db.add(Notification(user_id=uid, role=role, channel="in_app", subject=subject, body=body, dispute_id=dispute_id,
                            link=link, status="sent", sent_at=_now()))


def to_customer(db: Session, customer_id: str, subject: str, body: str, dispute_id: str | None = None,
                link: str | None = None, sms: str | None = None) -> None:
    """In-app (if the customer has a portal login) + email, and an SMS when `sms` text is given."""
    cust = db.get(Customer, customer_id)
    if not cust:
        return
    login = db.execute(select(User).where(User.customer_id == customer_id)).scalar_one_or_none()
    if login:
        db.add(Notification(user_id=login.id, channel="in_app", subject=subject, body=body, dispute_id=dispute_id,
                            link=link, status="sent", sent_at=_now()))
    db.add(Notification(channel="email", to_address=(login.email if login else cust.email), subject=subject,
                        body=_with_link(body, link), dispute_id=dispute_id, link=link, status="queued"))
    if sms:
        db.add(Notification(channel="sms", to_address=cust.phone, subject=subject, body=sms, dispute_id=dispute_id,
                            status="queued"))


def to_address(db: Session, email: str, subject: str, body: str, link: str | None = None) -> None:
    db.add(Notification(channel="email", to_address=email, subject=subject, body=_with_link(body, link), link=link,
                        status="queued"))


def _with_link(body: str, link: str | None) -> str:
    return f"{body}\n\n{settings.public_url}{link}" if link else body


# --- delivery ------------------------------------------------------------------------------------
def _send_email(to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.smtp_from, to, subject
    msg.set_content(body + "\n\n-- \nThis is an automated message from the Fraud Investigation Platform (demo).")
    if settings.smtp_tls == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
        if settings.smtp_tls == "starttls":
            server.starttls(context=ssl.create_default_context())
    with server:
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def _send_sms(to: str, body: str) -> str:
    """Send through Twilio's Messages API. Returns Twilio's message id (SID)."""
    url = f"{settings.twilio_api_base}/2010-04-01/Accounts/{settings.twilio_sid}/Messages.json"
    data = urllib.parse.urlencode({"To": to, "From": settings.twilio_from, "Body": body[:600]}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    auth = base64.b64encode(f"{settings.twilio_sid}:{settings.twilio_token}".encode()).decode()
    req.add_header("Authorization", f"Basic {auth}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            reply = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:          # Twilio explains errors in JSON, e.g. code 21211 invalid number
        try:
            err = json.loads(exc.read())
            raise RuntimeError(f"Twilio error {err.get('code')}: {err.get('message')}") from None
        except (ValueError, AttributeError):
            raise RuntimeError(f"Twilio HTTP {exc.code}") from None
    if reply.get("status") in ("failed", "undelivered"):
        raise RuntimeError(f"Twilio status {reply.get('status')}: {reply.get('error_message')}")
    return reply.get("sid", "")


def deliver(n: Notification) -> None:
    """Send one queued email or SMS and update its status. Never raises."""
    try:
        if n.channel == "email":
            to = settings.email_redirect_to or n.to_address or ""
            if not settings.smtp_host:
                n.status, n.error = "logged", "SMTP not configured; kept in outbox"
            elif not settings.email_redirect_to and _reserved(to):
                n.status, n.error = "logged", "Reserved test domain; not sent"
            else:
                _send_email(to, n.subject, n.body)
                n.status, n.sent_at, n.error = "sent", _now(), None
        elif n.channel == "sms":
            to = settings.sms_redirect_to or n.to_address or ""
            if not (settings.twilio_sid and settings.twilio_token and settings.twilio_from):
                n.status, n.error = "logged", "SMS provider not configured; kept in outbox"
            elif not settings.sms_redirect_to and settings.demo_mode:
                n.status, n.error = "logged", "Demo mode: synthetic phone numbers are never texted"
            else:
                sid = _send_sms(to, n.body)
                n.status, n.sent_at, n.error = "sent", _now(), f"Twilio {sid}" if sid else None
    except Exception as exc:          # a failed send must never break the investigation
        log.warning("Notification %s failed: %s", n.id, exc)
        n.status, n.error = "failed", str(exc)[:500]


def dispatch_queued(limit: int = 100) -> int:
    """Deliver everything still queued. Called after each request that creates messages."""
    with session_scope() as db:
        rows = db.execute(select(Notification).where(Notification.status == "queued").order_by(Notification.id)
                          .limit(limit).with_for_update(skip_locked=True)).scalars().all()
        for n in rows:
            deliver(n)
        return len(rows)


def inbox_filter(user: User):
    """In-app messages addressed to this user."""
    return (Notification.channel == "in_app") & (Notification.user_id == user.id)
