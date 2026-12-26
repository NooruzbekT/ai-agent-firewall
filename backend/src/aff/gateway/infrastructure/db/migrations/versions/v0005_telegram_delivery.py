"""telegram_messages: что показывает карточка и напоминание; telegram_alerts — очередь тревог

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from aff.gateway.infrastructure.db.column_types import UtcDateTime

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

# Карточки решённых заявок остаются как есть; ждущие перерисуются с новыми кнопками.
_KEEP_CLOSED = """
UPDATE telegram_messages SET shown = coalesce((
    SELECT i.status || '|' || coalesce(o.status, '') || '|' || i.updated_at
    FROM intents i LEFT JOIN operations o ON o.intent_id = i.id
    WHERE i.id = telegram_messages.intent_id AND i.status <> 'pending_approval'
), '')
"""


def upgrade() -> None:
    op.add_column(
        "telegram_messages",
        sa.Column("shown", sa.String(96), nullable=False, server_default=""),
    )
    op.add_column("telegram_messages", sa.Column("remind_at", UtcDateTime(), nullable=True))
    op.add_column("telegram_messages", sa.Column("reminder_id", sa.BigInteger(), nullable=True))
    op.execute(_KEEP_CLOSED)
    op.create_table(
        "telegram_alerts",
        sa.Column("id", sa.Integer(), nullable=False, autoincrement=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_telegram_alerts"),
    )
    op.create_index("ix_telegram_alerts_status", "telegram_alerts", ["status"])


def downgrade() -> None:
    op.drop_table("telegram_alerts")
    with op.batch_alter_table("telegram_messages") as batch:
        batch.drop_column("reminder_id")
        batch.drop_column("remind_at")
        batch.drop_column("shown")
