"""two-factor authentication and upload virus scanning

Revision ID: 0003
Revises: 0002
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, Sequence[str], None] = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("mfa_enabled", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("users", sa.Column("mfa_secret_enc", sa.String(length=300), nullable=True))
    op.add_column("users", sa.Column("mfa_pending_enc", sa.String(length=300), nullable=True))
    op.add_column("users", sa.Column("mfa_recovery", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False))
    op.add_column("users", sa.Column("mfa_last_step", sa.BigInteger(), nullable=True))
    op.add_column("attachments", sa.Column("scan_status", sa.String(length=14), server_default="not_scanned", nullable=False))
    op.add_column("attachments", sa.Column("scan_engine", sa.String(length=80), nullable=True))


def downgrade() -> None:
    op.drop_column("attachments", "scan_engine")
    op.drop_column("attachments", "scan_status")
    for col in ("mfa_last_step", "mfa_recovery", "mfa_pending_enc", "mfa_secret_enc", "mfa_enabled"):
        op.drop_column("users", col)
