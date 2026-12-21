"""Settings, read from environment variables or a .env file at the repo root."""

from __future__ import annotations

import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]          # repo root
load_dotenv(ROOT / ".env")


def normalise_db_url(url: str) -> str:
    """Hosts (Render, Neon, Heroku) hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Settings:
    def __init__(self) -> None:
        self.database_url = normalise_db_url(os.getenv("DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/fraud"))
        self.data_dir = Path(os.getenv("DATA_DIR", ROOT / "data"))
        self.model_dir = Path(os.getenv("MODEL_DIR", ROOT / "models"))
        self.openai_api_key = os.getenv("OPENAI_API_KEY", "")
        self.openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self.openai_base_url = os.getenv("OPENAI_BASE_URL", "") or None   # optional: Azure/OpenRouter/proxy
        self.embedding_model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
        self.jwt_secret = os.getenv("JWT_SECRET", "dev-only-secret-change-me-in-production-0123456789")
        self.jwt_expire_minutes = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))
        self.pan_hash_key = os.getenv("PAN_HASH_KEY", "dev-only-pan-key")
        self.retrieval_top_k = int(os.getenv("RETRIEVAL_TOP_K", "5"))
        self.fraud_declaration_amount = float(os.getenv("FRAUD_DECLARATION_AMOUNT", "500"))
        self.demo_mode = os.getenv("DEMO_MODE", "true").lower() == "true"
        # first admin when DEMO_MODE is off (the demo users are only created in demo mode)
        self.admin_email = os.getenv("ADMIN_EMAIL", "")
        self.admin_password = os.getenv("ADMIN_PASSWORD", "")
        # public address of the web app, used in links inside emails
        self.public_url = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
        # notifications: email through SMTP, SMS through Twilio. Unset = kept in the outbox only.
        self.smtp_host = os.getenv("SMTP_HOST", "")
        self.smtp_port = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user = os.getenv("SMTP_USER", "")
        self.smtp_password = os.getenv("SMTP_PASSWORD", "")
        self.smtp_from = os.getenv("SMTP_FROM", "disputes@demo.bank")
        self.smtp_tls = os.getenv("SMTP_TLS", "starttls")     # starttls | ssl | none
        self.email_redirect_to = os.getenv("EMAIL_REDIRECT_TO", "")   # demo: send every email to this address
        self.twilio_sid = os.getenv("TWILIO_ACCOUNT_SID", "")
        self.twilio_token = os.getenv("TWILIO_AUTH_TOKEN", "")
        self.twilio_from = os.getenv("TWILIO_FROM", "")
        self.sms_redirect_to = os.getenv("SMS_REDIRECT_TO", "")
        self.max_upload_mb = float(os.getenv("MAX_UPLOAD_MB", "5"))
        self.twilio_api_base = os.getenv("TWILIO_API_BASE", "https://api.twilio.com").rstrip("/")
        # virus scanning of uploads with ClamAV (clamd). UPLOAD_SCAN: auto = scan when CLAMAV_HOST is set;
        # required = reject uploads when the scanner is unreachable; off = never scan.
        self.clamav_host = os.getenv("CLAMAV_HOST", "")
        self.clamav_port = int(os.getenv("CLAMAV_PORT", "3310"))
        self.upload_scan = os.getenv("UPLOAD_SCAN", "auto").lower()
        # two-factor authentication: roles that must use it. Default: every staff role outside demo mode.
        default_mfa = "" if self.demo_mode else "admin,analyst,auditor"
        self.mfa_required_roles = {r.strip() for r in os.getenv("MFA_REQUIRED_ROLES", default_mfa).split(",") if r.strip()}
        self.mfa_issuer = os.getenv("MFA_ISSUER", "Fraud Investigation Platform")
        self.mfa_encryption_key = os.getenv("MFA_ENCRYPTION_KEY", "")   # defaults to a key derived from JWT_SECRET
        self.login_max_failures = int(os.getenv("LOGIN_MAX_FAILURES", "5"))
        self.login_lock_minutes = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))
        # "Today" for the synthetic data, so ages and windows give the same answers forever
        self.as_of = datetime.fromisoformat(os.getenv("DATA_AS_OF", "2026-12-15T12:00:00"))

    @property
    def llm_mode(self) -> str:
        return "openai" if self.openai_api_key else "offline"

    @property
    def psycopg_url(self) -> str:
        """Plain psycopg URL (no SQLAlchemy driver prefix), used by the LangGraph checkpointer."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
