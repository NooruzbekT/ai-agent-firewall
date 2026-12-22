"""telegram_messages: строка на пару (intent, чат админа)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_COLUMNS = "intent_id, chat_id, message_id"


def _create(primary_key: tuple[str, ...]) -> None:
    op.create_table(
        "telegram_messages",
        sa.Column("intent_id", sa.String(64), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["intent_id"], ["intents.id"], name="fk_telegram_messages_intent_id_intents"
        ),
        sa.PrimaryKeyConstraint(*primary_key, name="pk_telegram_messages"),
    )


def _rebuild(primary_key: tuple[str, ...], copy_filter: str = "") -> None:
    # SQLite не умеет менять первичный ключ: таблица пересоздаётся с копированием строк.
    op.rename_table("telegram_messages", "telegram_messages_old")
    _create(primary_key)
    op.execute(
        f"INSERT INTO telegram_messages ({_COLUMNS}) "  # noqa: S608
        f"SELECT {_COLUMNS} FROM telegram_messages_old {copy_filter}"
    )
    op.drop_table("telegram_messages_old")


def upgrade() -> None:
    _rebuild(("intent_id", "chat_id"))


def downgrade() -> None:
    _rebuild(
        ("intent_id",),
        "WHERE rowid IN (SELECT MIN(rowid) FROM telegram_messages_old GROUP BY intent_id)",
    )
