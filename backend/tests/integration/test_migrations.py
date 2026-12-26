from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import event

from aff.gateway.application.dto import AgentContext
from aff.gateway.application.housekeeping import PurgeExpiredKeys
from aff.gateway.application.taint import SessionTaint
from aff.gateway.domain.ports.repositories import IntentFilter, OperationFilter
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.infrastructure.db.migrate import alembic_config, upgrade
from aff.gateway.infrastructure.db.session import create_engine
from aff.gateway.infrastructure.db.uow import SqlUnitOfWorkFactory
from tests.fakes.system import DEFAULT_NOW, FixedClock
from tests.fakes.uow import TEST_AUDIT_CHAIN

UPDATED = "2026-12-20T09:00:00.000000Z"
STOPPED = datetime(2026, 12, 20, 9, 30, tzinfo=UTC)
CLOSED = datetime(2026, 12, 20, 9, 45, 1, 250000, tzinfo=UTC)
OLD_KV = {
    "reconcile_stopped:op_1": STOPPED.isoformat(),
    "reconcile_window_closed:op_1": CLOSED.isoformat(),
    "reconcile_policy_blocked:op_2": "not a date",
    "taint:demo:run": json.dumps({"sources": ["crm"], "until": CLOSED.isoformat()}),
    "taint:demo:broken": "{",
    "alert:rollback:op_1": "sent",
    "security_events:bank": "evt_9",
}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "gateway.db"


@pytest.fixture
def url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def fill(path: Path) -> None:
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        for n in ("1", "2"):
            conn.execute(
                "INSERT INTO intents (id, agent_id, action, params_json, params_hash, status,"
                " decision_json, preview_json, risk_json, created_at, updated_at)"
                " VALUES (?, 'demo', 'bank.transfer', '{}', 'h', 'unknown', '{}', '{}', '{}',"
                " ?, ?)",
                (f"int_{n}", UPDATED, UPDATED),
            )
            conn.execute(
                "INSERT INTO operations (id, intent_id, action, params_json, status, result_json,"
                " compensation_data_json, updated_at)"
                " VALUES (?, ?, 'bank.transfer', '{}', 'unknown', '{}', '{}', ?)",
                (f"op_{n}", f"int_{n}", UPDATED),
            )
        conn.executemany("INSERT INTO kv (key, value) VALUES (?, ?)", OLD_KV.items())


def rows(path: Path, sql: str) -> dict[str, tuple[Any, ...]]:
    with closing(sqlite3.connect(path)) as conn:
        return {row[0]: row[1:] for row in conn.execute(sql)}


@pytest.fixture
async def uow(url: str) -> AsyncIterator[SqlUnitOfWorkFactory]:
    engine = create_engine(url)
    yield SqlUnitOfWorkFactory(engine, TEST_AUDIT_CHAIN)
    await engine.dispose()


async def test_reconcile_marks_move_to_operations(
    path: Path, url: str, uow: SqlUnitOfWorkFactory
) -> None:
    upgrade(url, "0003")
    fill(path)
    upgrade(url)

    async with uow(read_only=True) as tx:
        first, second = await tx.operations.get("op_1"), await tx.operations.get("op_2")
    assert first is not None
    assert second is not None
    assert (first.reconcile.stopped_at, first.reconcile.closed_at) == (STOPPED, CLOSED)
    assert (first.reconcile.blocked_at, first.reconcile.attempts) == (None, 0)
    # Время отметки не читается: вместо него берётся updated_at операции.
    assert second.reconcile.blocked_at == second.updated_at
    kv = rows(path, "SELECT key, value, expires_at FROM kv")
    kept = {k: v for k, v in OLD_KV.items() if not k.startswith("reconcile_")}
    assert {key: value for key, (value, _) in kv.items()} == kept
    assert kv["taint:demo:run"][1] == "2026-12-20T09:45:01.250000Z"
    assert kv["taint:demo:broken"][1] is None
    assert kv["security_events:bank"][1] is None
    assert kv["alert:rollback:op_1"][1] > datetime.now(UTC).isoformat()


def test_downgrade_returns_marks_to_kv(path: Path, url: str) -> None:
    upgrade(url, "0003")
    fill(path)
    upgrade(url, "0004")
    command.downgrade(alembic_config(url), "0003")

    kv = rows(path, "SELECT key, value FROM kv")
    assert {key: value for key, (value,) in kv.items()} == {
        **OLD_KV,
        "reconcile_policy_blocked:op_2": "2026-12-20T09:00:00+00:00",
    }
    upgrade(url)


async def test_expired_keys_are_purged(url: str, uow: SqlUnitOfWorkFactory) -> None:
    upgrade(url)
    clock = FixedClock()
    taint = SessionTaint(clock=clock, ttl=timedelta(minutes=15))
    ctx = AgentContext(agent_id="demo", session="run")
    async with uow() as tx:
        await taint.mark(tx, ctx, ["crm.customers.notes"])
        await tx.kv.set("security_events:bank", "evt_1")
        await tx.commit()
    purge = PurgeExpiredKeys(uow=uow, clock=clock)

    clock.advance(15 * 60 - 1)
    assert await purge() == 0
    async with uow(read_only=True) as tx:
        assert await taint.sources(tx, ctx) == ("crm.customers.notes",)

    clock.advance(1)
    assert await purge() == 1
    async with uow(read_only=True) as tx:
        assert await taint.sources(tx, ctx) == ()
        assert await tx.kv.get("security_events:bank") == "evt_1"


async def test_frequent_queries_use_indexes(url: str) -> None:
    upgrade(url)
    engine = create_engine(url)
    plans: dict[str, str] = {}

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def explain(_c: Any, cursor: Any, sql: str, params: Any, *_: Any) -> None:
        if sql.startswith("SELECT"):
            cursor.execute(f"EXPLAIN QUERY PLAN {sql}", params)
            plans[query] = "\n".join(row[3] for row in cursor.fetchall())

    now = DEFAULT_NOW
    unknown = (OperationStatus.UNKNOWN,)
    async with SqlUnitOfWorkFactory(engine, TEST_AUDIT_CHAIN)(read_only=True) as tx:
        query = "expire"
        await tx.intents.list(IntentFilter(statuses=(IntentStatus.APPROVED,), expired_by=now))
        query = "count_pending"
        await tx.intents.count_pending("demo", now)
        query = "human_decisions"
        await tx.intents.human_decisions(now)
        query = "reconcile_due"
        await tx.operations.list(
            OperationFilter(statuses=unknown, updated_after=now, reconcile_due=now)
        )
        query = "close_window"
        await tx.operations.list(
            OperationFilter(statuses=unknown, updated_before=now, reconcile_open=True)
        )
        query = "trail"
        await tx.audit.trail(["int_1"])
        query = "missing_intents"
        await tx.audit.missing_intents(20)
        query = "count_by_event"
        await tx.audit.count_by_event()
    await engine.dispose()

    expected = {
        "expire": "ix_intents_status_expires_at (status=? AND expires_at<?)",
        "count_pending": "ix_intents_agent_id_status (agent_id=?",
        "human_decisions": "ix_intents_decided_at (decided_at>?)",
        "reconcile_due": "ix_operations_status_updated_at (status=? AND updated_at>?)",
        "close_window": "ix_operations_status_updated_at (status=? AND updated_at<?)",
        "trail": "ix_audit_log_intent_id (intent_id=?)",
        "missing_intents": "ix_audit_log_event (event=?)",
        "count_by_event": "ix_audit_log_event",
    }
    assert {q: plans[q] for q, index in expected.items() if index not in plans[q]} == {}
