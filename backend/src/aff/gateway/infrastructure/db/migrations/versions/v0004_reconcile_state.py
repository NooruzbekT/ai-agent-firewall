"""состояние сверки — в operations, срок записей kv, индексы под запросы

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-25
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from alembic import op

from aff.gateway.infrastructure.db.column_types import UtcDateTime

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_MARKS = {
    "reconcile_stopped:": "reconcile_stopped_at",
    "reconcile_policy_blocked:": "reconcile_blocked_at",
    "reconcile_window_closed:": "reconcile_closed_at",
}
_TAINT = "taint:"
_ALERT = "alert:"
_ALERT_TTL = timedelta(days=30)

_operations = sa.table(
    "operations",
    sa.column("id", sa.String),
    sa.column("updated_at", UtcDateTime()),
    *(sa.column(name, UtcDateTime()) for name in _MARKS.values()),
)
_kv = sa.table(
    "kv",
    sa.column("key", sa.String),
    sa.column("value", sa.Text),
    sa.column("expires_at", UtcDateTime()),
)


def _parse(raw: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _taint_until(raw: str) -> datetime | None:
    try:
        return _parse(json.loads(raw)["until"])
    except (ValueError, KeyError, TypeError):
        return None


def _entries(prefix: str) -> Sequence[tuple[str, str]]:
    # Не LIKE: `_` в нём — любой символ.
    key = _kv.c.key
    stmt = sa.select(key, _kv.c.value).where(sa.func.substr(key, 1, len(prefix)) == prefix)
    return [(k, value) for k, value in op.get_bind().execute(stmt)]


def _marks_to_columns() -> None:
    bind = op.get_bind()
    for prefix, column in _MARKS.items():
        for key, value in _entries(prefix):
            # Отметка без читаемого времени всё равно действует: иначе повторы возобновились бы.
            at = _parse(value) or _operations.c.updated_at
            bind.execute(
                sa.update(_operations)
                .where(_operations.c.id == key.removeprefix(prefix))
                .values({column: at})
            )
            bind.execute(sa.delete(_kv).where(_kv.c.key == key))


def _expire(key: str, at: datetime) -> None:
    op.get_bind().execute(sa.update(_kv).where(_kv.c.key == key).values(expires_at=at))


def upgrade() -> None:
    op.add_column(
        "operations",
        sa.Column("reconcile_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("operations", sa.Column("reconcile_next_at", UtcDateTime(), nullable=True))
    for column in _MARKS.values():
        op.add_column("operations", sa.Column(column, UtcDateTime(), nullable=True))
    op.add_column("kv", sa.Column("expires_at", UtcDateTime(), nullable=True))

    _marks_to_columns()
    for key, value in _entries(_TAINT):
        # Испорченная метка срока не получает: она продолжает требовать человека.
        if (until := _taint_until(value)) is not None:
            _expire(key, until)
    for key, _ in _entries(_ALERT):
        _expire(key, datetime.now(UTC) + _ALERT_TTL)

    op.drop_index("ix_intents_status", table_name="intents")
    op.drop_index("ix_intents_created_at", table_name="intents")
    op.drop_index("ix_intents_expires_at", table_name="intents")
    op.drop_index("ix_operations_status", table_name="operations")
    op.create_index("ix_intents_status_expires_at", "intents", ["status", "expires_at"])
    op.create_index("ix_intents_agent_id_status", "intents", ["agent_id", "status"])
    op.create_index("ix_intents_action_agent_id", "intents", ["action", "agent_id"])
    op.create_index("ix_intents_decided_at", "intents", ["decided_at"])
    op.create_index("ix_operations_status_updated_at", "operations", ["status", "updated_at"])
    op.create_index("ix_kv_expires_at", "kv", ["expires_at"])


def downgrade() -> None:
    bind = op.get_bind()
    for prefix, column in _MARKS.items():
        marked = _operations.c[column]
        rows = bind.execute(sa.select(_operations.c.id, marked).where(marked.is_not(None))).all()
        for operation_id, at in rows:
            bind.execute(sa.insert(_kv).values(key=prefix + operation_id, value=at.isoformat()))

    op.drop_index("ix_kv_expires_at", table_name="kv")
    op.drop_index("ix_operations_status_updated_at", table_name="operations")
    op.drop_index("ix_intents_decided_at", table_name="intents")
    op.drop_index("ix_intents_action_agent_id", table_name="intents")
    op.drop_index("ix_intents_agent_id_status", table_name="intents")
    op.drop_index("ix_intents_status_expires_at", table_name="intents")
    with op.batch_alter_table("kv") as batch:
        batch.drop_column("expires_at")
    with op.batch_alter_table("operations") as batch:
        batch.drop_column("reconcile_attempts")
        batch.drop_column("reconcile_next_at")
        for column in _MARKS.values():
            batch.drop_column(column)
    op.create_index("ix_operations_status", "operations", ["status"])
    op.create_index("ix_intents_expires_at", "intents", ["expires_at"])
    op.create_index("ix_intents_created_at", "intents", ["created_at"])
    op.create_index("ix_intents_status", "intents", ["status"])
