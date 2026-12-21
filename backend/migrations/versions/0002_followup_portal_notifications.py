"""portal uploads notifications users

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21 10:06:55.457865

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('attachments',
    sa.Column('id', sa.String(length=20), nullable=False),
    sa.Column('dispute_id', sa.String(length=20), nullable=False),
    sa.Column('missing_item', sa.String(length=40), nullable=True),
    sa.Column('filename', sa.String(length=200), nullable=False),
    sa.Column('content_type', sa.String(length=60), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('data', sa.LargeBinary(), nullable=False),
    sa.Column('uploaded_by', sa.String(length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['dispute_id'], ['disputes.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_attachments_dispute_id'), 'attachments', ['dispute_id'], unique=False)
    op.create_table('notifications',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.String(length=20), nullable=True),
    sa.Column('role', sa.String(length=12), nullable=True),
    sa.Column('channel', sa.String(length=8), nullable=False),
    sa.Column('to_address', sa.String(length=200), nullable=True),
    sa.Column('subject', sa.String(length=200), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('dispute_id', sa.String(length=20), nullable=True),
    sa.Column('link', sa.String(length=200), nullable=True),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.Column('sent_at', sa.DateTime(), nullable=True),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_notifications_dispute_id'), 'notifications', ['dispute_id'], unique=False)
    op.create_index(op.f('ix_notifications_role'), 'notifications', ['role'], unique=False)
    op.create_index(op.f('ix_notifications_user_id'), 'notifications', ['user_id'], unique=False)
    op.create_table('password_tokens',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('user_id', sa.String(length=20), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('purpose', sa.String(length=12), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.Column('used_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_index(op.f('ix_password_tokens_user_id'), 'password_tokens', ['user_id'], unique=False)
    op.add_column('investigations', sa.Column('run_number', sa.Integer(), server_default='1', nullable=False))
    op.add_column('investigations', sa.Column('supplied', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.drop_constraint(op.f('investigations_dispute_id_key'), 'investigations', type_='unique')
    op.create_index(op.f('ix_investigations_dispute_id'), 'investigations', ['dispute_id'], unique=False)
    op.add_column('missing_info', sa.Column('policy', sa.String(length=20), nullable=True))
    op.add_column('missing_info', sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('missing_info', sa.Column('answered_by', sa.String(length=20), nullable=True))
    op.add_column('missing_info', sa.Column('answered_at', sa.DateTime(), nullable=True))
    op.add_column('users', sa.Column('customer_id', sa.String(length=20), nullable=True))
    op.add_column('users', sa.Column('failed_logins', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('locked_until', sa.DateTime(), nullable=True))
    op.add_column('users', sa.Column('must_change_password', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=True))
    op.create_unique_constraint('users_customer_id_key', 'users', ['customer_id'])
    op.create_foreign_key('users_customer_id_fkey', 'users', 'customers', ['customer_id'], ['id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('users_customer_id_fkey', 'users', type_='foreignkey')
    op.drop_constraint('users_customer_id_key', 'users', type_='unique')
    for col in ('created_at', 'must_change_password', 'locked_until', 'failed_logins', 'customer_id'):
        op.drop_column('users', col)
    for col in ('answered_at', 'answered_by', 'response', 'policy'):
        op.drop_column('missing_info', col)
    op.drop_index(op.f('ix_investigations_dispute_id'), table_name='investigations')
    op.create_unique_constraint('investigations_dispute_id_key', 'investigations', ['dispute_id'])
    op.drop_column('investigations', 'supplied')
    op.drop_column('investigations', 'run_number')
    op.drop_table('password_tokens')
    op.drop_table('notifications')
    op.drop_table('attachments')
