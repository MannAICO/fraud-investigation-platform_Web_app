"""Database schema (SQLAlchemy 2.0). See docs/schema.md for a diagram."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import (BigInteger, Boolean, Computed, DateTime, Float, ForeignKey, Index, Integer, LargeBinary,
                        Numeric, String, Text, func)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# --- core banking data (synthetic) -------------------------------------------------
class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(40))
    home_country: Mapped[str] = mapped_column(String(2))
    risk_tier: Mapped[str] = mapped_column(String(10), default="standard")
    created_at: Mapped[datetime] = mapped_column(DateTime)
    cards: Mapped[list["Card"]] = relationship(back_populates="customer")


class Card(Base):
    """Full card numbers are never stored: only the last 4 digits and a keyed hash (token)."""
    __tablename__ = "cards"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    pan_last4: Mapped[str] = mapped_column(String(4))
    pan_token: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="active")   # active | blocked
    issued_at: Mapped[datetime] = mapped_column(DateTime)
    customer: Mapped[Customer] = relationship(back_populates="cards")


class Merchant(Base):
    __tablename__ = "merchants"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    mcc: Mapped[str] = mapped_column(String(4))
    category: Mapped[str] = mapped_column(String(40))
    country: Mapped[str] = mapped_column(String(2))
    risk_level: Mapped[str] = mapped_column(String(8))     # low | medium | high


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id"))
    merchant_id: Mapped[str] = mapped_column(ForeignKey("merchants.id"))
    amount: Mapped[float] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    ts: Mapped[datetime] = mapped_column(DateTime)
    channel: Mapped[str] = mapped_column(String(10))        # pos | online | atm
    country: Mapped[str] = mapped_column(String(2))
    device_id: Mapped[Optional[str]] = mapped_column(String(40))
    ip_country: Mapped[Optional[str]] = mapped_column(String(2))
    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False)
    # Ground truth from the generator. Used to train and evaluate the model, never as a feature.
    is_fraud: Mapped[bool] = mapped_column(Boolean, default=False)
    fraud_pattern: Mapped[Optional[str]] = mapped_column(String(30))
    __table_args__ = (Index("ix_txn_card_ts", "card_id", "ts"),)


# --- disputes and investigations ------------------------------------------------------
class Dispute(Base):
    __tablename__ = "disputes"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    transaction_id: Mapped[str] = mapped_column(String(20))   # not a FK: customers sometimes quote wrong ids
    complaint_masked: Mapped[str] = mapped_column(Text)       # PII is masked before this is written
    reason: Mapped[Optional[str]] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="open")   # open | pending_approval | awaiting_customer | closed
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    sla_due_at: Mapped[datetime] = mapped_column(DateTime)
    created_by: Mapped[Optional[str]] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Investigation(Base):
    __tablename__ = "investigations"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    dispute_id: Mapped[str] = mapped_column(ForeignKey("disputes.id"), index=True)
    run_number: Mapped[int] = mapped_column(Integer, default=1)   # re-runs after follow-up information (DP-7)
    supplied: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)   # follow-up answers used by this run
    thread_id: Mapped[str] = mapped_column(String(40))        # LangGraph checkpoint thread
    reason: Mapped[Optional[str]] = mapped_column(String(40))
    reason_confidence: Mapped[Optional[float]] = mapped_column(Float)
    fraud_score: Mapped[Optional[float]] = mapped_column(Float)
    model_version: Mapped[Optional[str]] = mapped_column(String(40))
    signals: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    recommendation: Mapped[Optional[str]] = mapped_column(String(30))
    policy_section: Mapped[Optional[str]] = mapped_column(String(20))
    explanation: Mapped[Optional[str]] = mapped_column(Text)
    trace: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    llm_mode: Mapped[str] = mapped_column(String(10), default="offline")
    status: Mapped[str] = mapped_column(String(20), default="running")   # running | pending_approval | approved | rejected | superseded
    final_outcome: Mapped[Optional[str]] = mapped_column(String(30))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    source_ref: Mapped[str] = mapped_column(String(200))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))     # sha256 of content: proves it wasn't altered
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MissingInfo(Base):
    __tablename__ = "missing_info"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id"), index=True)
    item: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    policy: Mapped[Optional[str]] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default="requested")   # requested | received
    response: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)       # {value, note, attachment_ids}
    answered_by: Mapped[Optional[str]] = mapped_column(String(20))
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class PolicyChunk(Base):
    __tablename__ = "policy_chunks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc: Mapped[str] = mapped_column(String(80))
    section_id: Mapped[str] = mapped_column(String(20), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    embedding = mapped_column(Vector())                       # any dimension: local (256) or OpenAI (1536)
    embedding_model: Mapped[str] = mapped_column(String(60))
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', title || ' ' || text)", persisted=True))


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id"), index=True)
    content_md: Mapped[str] = mapped_column(Text)
    claims: Mapped[list[Any]] = mapped_column(JSONB)          # [{text, evidence_ids, policy_ids}]
    grounding: Mapped[dict[str, Any]] = mapped_column(JSONB)
    grounding_score: Mapped[float] = mapped_column(Float)
    model: Mapped[str] = mapped_column(String(60))
    prompt_version: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id"), index=True)
    reviewer_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(String(10))         # approve | reject
    final_outcome: Mapped[str] = mapped_column(String(30))
    note: Mapped[Optional[str]] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# --- platform ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    role: Mapped[str] = mapped_column(String(12))             # analyst | auditor | admin | customer
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    customer_id: Mapped[Optional[str]] = mapped_column(ForeignKey("customers.id"), unique=True)   # customer logins only
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # two-factor authentication (TOTP, authenticator app). Secrets are encrypted; recovery codes are hashed.
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    mfa_secret_enc: Mapped[Optional[str]] = mapped_column(String(300))
    mfa_pending_enc: Mapped[Optional[str]] = mapped_column(String(300))
    mfa_recovery: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    mfa_last_step: Mapped[Optional[int]] = mapped_column(BigInteger)       # blocks reuse of the same code
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, server_default=func.now())


class PasswordToken(Base):
    """One-time token for password reset or first-time account activation. Only its SHA-256 is stored."""
    __tablename__ = "password_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(12))          # reset | activate
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Attachment(Base):
    """Customer files (receipts, statements, emails). Stored in the database so the app also runs on
    hosts without a persistent disk. Type is checked by file signature, not just the extension."""
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    dispute_id: Mapped[str] = mapped_column(ForeignKey("disputes.id"), index=True)
    missing_item: Mapped[Optional[str]] = mapped_column(String(40))
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    scan_status: Mapped[str] = mapped_column(String(14), default="not_scanned", server_default="not_scanned")   # clean | not_scanned
    scan_engine: Mapped[Optional[str]] = mapped_column(String(80))
    uploaded_by: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Notification(Base):
    """Every message to a customer or staff member. In-app messages are shown in the app; email and SMS go
    through SMTP / Twilio when configured, otherwise they are kept here with status 'logged' (outbox)."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id"), index=True)   # in-app recipient
    role: Mapped[Optional[str]] = mapped_column(String(12), index=True)                  # or a whole role, e.g. analyst
    channel: Mapped[str] = mapped_column(String(8))           # in_app | email | sms
    to_address: Mapped[Optional[str]] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    dispute_id: Mapped[Optional[str]] = mapped_column(String(20), index=True)
    link: Mapped[Optional[str]] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="queued")   # queued | sent | logged | failed | read
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AuditLog(Base):
    """Append-only (a database trigger blocks UPDATE and DELETE) and hash-chained."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str] = mapped_column(String(30), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class MLModel(Base):
    __tablename__ = "ml_models"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(40), unique=True)
    algorithm: Mapped[str] = mapped_column(String(60))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    threshold: Mapped[float] = mapped_column(Float)
    features: Mapped[list[Any]] = mapped_column(JSONB)
    artifact_path: Mapped[str] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    trained_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    set_name: Mapped[str] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(10))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RuleTest(Base):
    """A saved backtest of a proposed fraud rule: who tested what, on which window, with what result."""
    __tablename__ = "rule_tests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80))
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    window_days: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(40))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)       # headline numbers
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)        # full result, to reopen later
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


# --- AI assistant access (MCP) ----------------------------------------------------------------------
class McpKey(Base):
    """A personal access key that lets an AI assistant (Claude, via MCP) act as this staff user.
    Only a SHA-256 hash is stored; the key itself is shown once when it is created."""
    __tablename__ = "mcp_keys"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    prefix: Mapped[str] = mapped_column(String(16))                  # first characters, to recognise a key
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AiSuggestion(Base):
    """A decision suggested by an AI assistant through MCP. It changes nothing: an analyst still decides in the app."""
    __tablename__ = "ai_suggestions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id"), index=True)
    agree: Mapped[bool] = mapped_column(Boolean)                     # agrees with the platform's recommendation?
    outcome: Mapped[str] = mapped_column(String(30))                  # the outcome it suggests
    reasoning: Mapped[str] = mapped_column(Text)
    key_id: Mapped[int] = mapped_column(ForeignKey("mcp_keys.id"))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
