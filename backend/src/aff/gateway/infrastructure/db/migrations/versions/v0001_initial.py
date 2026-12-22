"""начальная схема шлюза

Revision ID: 0001
Revises:
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from aff.gateway.infrastructure.db.column_types import UtcDateTime

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_AUDIT_GUARDS = (
    ("audit_log_no_update", "UPDATE"),
    ("audit_log_no_delete", "DELETE"),
)


def upgrade() -> None:
    op.create_table(
        "intents",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("agent_id", sa.String(128), nullable=False),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False),
        sa.Column("params_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("decision_json", sa.Text(), nullable=False),
        sa.Column("preview_json", sa.Text(), nullable=False),
        sa.Column("risk_json", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.Column("decided_by", sa.String(128), nullable=True),
        sa.Column("decided_at", UtcDateTime(), nullable=True),
        sa.Column("expires_at", UtcDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_intents"),
    )
    op.create_index("ix_intents_status", "intents", ["status"])
    op.create_index("ix_intents_created_at", "intents", ["created_at"])
    op.create_index("ix_intents_expires_at", "intents", ["expires_at"])

    op.create_table(
        "tokens",
        sa.Column("jti", sa.String(64), nullable=False),
        sa.Column("intent_id", sa.String(64), nullable=False),
        sa.Column("params_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("issued_at", UtcDateTime(), nullable=False),
        sa.Column("expires_at", UtcDateTime(), nullable=False),
        sa.Column("used_at", UtcDateTime(), nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["intent_id"], ["intents.id"], name="fk_tokens_intent_id_intents"),
        sa.PrimaryKeyConstraint("jti", name="pk_tokens"),
        sa.UniqueConstraint("intent_id", name="uq_tokens_intent_id"),
    )

    op.create_table(
        "operations",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("intent_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("external_ref", sa.String(256), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("compensation_data_json", sa.Text(), nullable=False),
        sa.Column("compensation_result_json", sa.Text(), nullable=True),
        sa.Column("executed_at", UtcDateTime(), nullable=True),
        sa.Column("rolled_back_at", UtcDateTime(), nullable=True),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["intent_id"], ["intents.id"], name="fk_operations_intent_id_intents"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_operations"),
        sa.UniqueConstraint("intent_id", name="uq_operations_intent_id"),
    )
    op.create_index("ix_operations_status", "operations", ["status"])
    op.create_index("ix_operations_action", "operations", ["action"])

    op.create_table(
        "audit_log",
        sa.Column("seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("ts", UtcDateTime(), nullable=False),
        sa.Column("event", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("agent_id", sa.String(128), nullable=True),
        sa.Column("intent_id", sa.String(64), nullable=True),
        sa.Column("operation_id", sa.String(64), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("data_json", sa.Text(), nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("seq", name="pk_audit_log"),
        sa.UniqueConstraint("id", name="uq_audit_log_id"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_audit_log_event", "audit_log", ["event"])
    op.create_index("ix_audit_log_intent_id", "audit_log", ["intent_id"])
    for name, statement in _AUDIT_GUARDS:
        op.execute(
            f"CREATE TRIGGER {name} BEFORE {statement} ON audit_log "
            "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END"
        )

    op.create_table(
        "telegram_messages",
        sa.Column("intent_id", sa.String(64), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["intent_id"], ["intents.id"], name="fk_telegram_messages_intent_id_intents"
        ),
        sa.PrimaryKeyConstraint("intent_id", name="pk_telegram_messages"),
    )

    op.create_table(
        "kv",
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key", name="pk_kv"),
    )


def downgrade() -> None:
    op.drop_table("kv")
    op.drop_table("telegram_messages")
    for name, _ in _AUDIT_GUARDS:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_audit_log_intent_id", table_name="audit_log")
    op.drop_index("ix_audit_log_event", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("ix_operations_action", table_name="operations")
    op.drop_index("ix_operations_status", table_name="operations")
    op.drop_table("operations")
    op.drop_table("tokens")
    op.drop_index("ix_intents_expires_at", table_name="intents")
    op.drop_index("ix_intents_created_at", table_name="intents")
    op.drop_index("ix_intents_status", table_name="intents")
    op.drop_table("intents")
