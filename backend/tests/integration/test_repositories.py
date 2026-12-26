from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command, op
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy.exc import DBAPIError, IntegrityError

from aff.gateway.domain.entities.audit_event import AuditEvent, AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.ports.repositories import AuditFilter, IntentFilter
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment
from aff.gateway.infrastructure.db import repositories
from aff.gateway.infrastructure.db.migrate import alembic_config, sync_url, upgrade
from aff.gateway.infrastructure.db.models import Base
from aff.gateway.infrastructure.db.session import create_engine
from aff.gateway.infrastructure.db.telegram_messages import CardKey, SentCard, SqlTelegramMessages
from aff.gateway.infrastructure.db.uow import SqlUnitOfWorkFactory
from tests.fakes.system import DEFAULT_NOW
from tests.fakes.uow import TEST_AUDIT_CHAIN, InMemoryUnitOfWorkFactory

TRANSFER = ActionName("bank", "transfer")


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/nested/gateway.db"
    upgrade(url)
    return url


@pytest.fixture
async def uow(db_url: str) -> AsyncIterator[SqlUnitOfWorkFactory]:
    engine = create_engine(db_url)
    yield SqlUnitOfWorkFactory(engine, TEST_AUDIT_CHAIN)
    await engine.dispose()


def make_intent(intent_id: str = "int_000001", **changes: object) -> Intent:
    intent = Intent.create(
        id=intent_id,
        agent_id="demo-agent",
        action=TRANSFER,
        params={"from_account": "ACC-1", "to_account": "ACC-2", "amount": Decimal("100")},
        decision=Decision(Effect.ALLOW, ("transfer-allow",), ("ok",)),
        preview=Preview(
            Simulation.NATIVE,
            Reversibility.COMPENSATABLE,
            would_succeed=True,
            before={"ACC-1": {"balance": Decimal("500.00")}},
            after={"ACC-1": {"balance": Decimal("400.00")}},
            diff=(DiffItem("ACC-1.balance", Decimal("500.00"), Decimal("400.00")),),
        ),
        risk=RiskAssessment.of(30, ("amount is 20% of source balance",)),
        now=DEFAULT_NOW,
    )
    return replace(intent, **changes)  # type: ignore[arg-type]


def make_token(intent: Intent, jti: str = "tok_000001") -> IntentToken:
    return IntentToken.issue(
        jti=jti,
        intent_id=intent.id,
        params_hash=intent.params_hash,
        now=DEFAULT_NOW,
        expires_at=DEFAULT_NOW + timedelta(seconds=120),
    )


def event(n: int, **data: object) -> AuditEvent:
    return AuditEvent(
        id=f"evt_{n:06d}",
        ts=DEFAULT_NOW + timedelta(microseconds=n),
        event=AuditEventType.AGENT_REQUEST,
        actor="agent:demo-agent",
        data={"n": n, "amount": Decimal("100.50"), **data},  # type: ignore[dict-item]
    )


def test_migrations_match_models_and_rerun_cleanly(db_url: str) -> None:
    engine = create_sync_engine(sync_url(db_url))
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    engine.dispose()
    upgrade(db_url)


async def test_intent_round_trip_keeps_types(uow: SqlUnitOfWorkFactory) -> None:
    intent = make_intent()
    async with uow() as tx:
        await tx.intents.add(intent)
        await tx.commit()
    async with uow() as tx:
        loaded = await tx.intents.get(intent.id)
    assert loaded == intent
    assert loaded is not None
    assert loaded.params["amount"] == Decimal("100")
    assert str(loaded.params["amount"]) == "100"
    assert isinstance(loaded.preview.diff[0].before, Decimal)


async def test_uncommitted_work_is_rolled_back(uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        await tx.intents.add(make_intent())
    async with uow() as tx:
        assert await tx.intents.get("int_000001") is None


async def test_intent_list_filters_and_pages(uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        for n in range(1, 6):
            status = IntentStatus.APPROVED if n % 2 else IntentStatus.DENIED
            await tx.intents.add(make_intent(f"int_{n:06d}", status=status))
        await tx.commit()
    async with uow() as tx:
        first = await tx.intents.list(IntentFilter(statuses=(IntentStatus.APPROVED,)), limit=2)
        assert [i.id for i in first.items] == ["int_000005", "int_000003"]
        assert first.next_cursor == "int_000003"
        rest = await tx.intents.list(
            IntentFilter(statuses=(IntentStatus.APPROVED,)), cursor=first.next_cursor, limit=2
        )
        assert [i.id for i in rest.items] == ["int_000001"]
        assert rest.next_cursor is None


async def test_token_consume_is_single_use(uow: SqlUnitOfWorkFactory) -> None:
    intent = make_intent()
    async with uow() as tx:
        await tx.intents.add(intent)
        await tx.tokens.add(make_token(intent))
        await tx.commit()

    async def consume() -> bool:
        async with uow() as tx:
            won = await tx.tokens.consume("tok_000001", DEFAULT_NOW)
            await tx.commit()
            return won

    results = await asyncio.gather(*(consume() for _ in range(5)))
    assert sorted(results) == [False, False, False, False, True]


async def test_expired_token_cannot_be_consumed(uow: SqlUnitOfWorkFactory) -> None:
    intent = make_intent()
    async with uow() as tx:
        await tx.intents.add(intent)
        await tx.tokens.add(make_token(intent))
        assert not await tx.tokens.consume("tok_000001", DEFAULT_NOW + timedelta(seconds=120))


async def test_token_needs_existing_intent(uow: SqlUnitOfWorkFactory) -> None:
    with pytest.raises(DBAPIError):
        async with uow() as tx:
            await tx.tokens.add(make_token(make_intent("int_404")))


async def test_has_executed(uow: SqlUnitOfWorkFactory) -> None:
    intent = make_intent()
    operation = Operation.start(
        id="op_000001", intent_id=intent.id, action=TRANSFER, params=intent.params, now=DEFAULT_NOW
    )
    async with uow() as tx:
        await tx.intents.add(intent)
        await tx.operations.add(operation)
        assert not await tx.operations.has_executed(TRANSFER, "to_account", "ACC-2")
        operation.mark_executed(DEFAULT_NOW, external_ref="T-1", result={}, compensation_data={})
        await tx.operations.save(operation)
        assert await tx.operations.has_executed(TRANSFER, "to_account", "ACC-2")
        assert not await tx.operations.has_executed(TRANSFER, "to_account", "ACC-3")
        with pytest.raises(ValueError, match="field"):
            await tx.operations.has_executed(TRANSFER, "to_account') OR 1=1 --", "x")


async def test_audit_chain_append_and_verify(uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        records = [await tx.audit.append(event(n)) for n in range(1, 4)]
        await tx.commit()
    assert [r.seq for r in records] == [1, 2, 3]
    assert records[1].prev_hash == records[0].hash
    async with uow() as tx:
        assert (await tx.audit.verify()).valid
        page = await tx.audit.list(AuditFilter(), limit=2)
        assert [r.seq for r in page.items] == [3, 2]
        assert page.items[0] == records[2]
        rest = await tx.audit.list(AuditFilter(), cursor=page.next_cursor, limit=2)
        assert [r.seq for r in rest.items] == [1]


@pytest.mark.parametrize("cursor", ["", "-1", "1.5", "\u0662", "\u00b2"])
async def test_audit_cursor_must_be_ascii_digits(uow: SqlUnitOfWorkFactory, cursor: str) -> None:
    async with uow() as tx:
        with pytest.raises(InvalidParamsError):
            await tx.audit.list(AuditFilter(), cursor=cursor, limit=2)


async def test_audit_log_is_append_only(db_url: str, uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        await tx.audit.append(event(1))
        await tx.commit()
    path = db_url.split("///", 1)[1]
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE audit_log SET actor = 'x'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_log")


async def test_audit_chain_detects_tampering(db_url: str, uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        for n in range(1, 4):
            await tx.audit.append(event(n))
        await tx.commit()
    path = db_url.split("///", 1)[1]
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        conn.execute("DROP TRIGGER audit_log_no_update")
        # 100.50 -> "100.50": те же цифры, другой JSON-тип.
        conn.execute(
            "UPDATE audit_log SET data_json = replace(data_json, '100.50', '\"100.50\"') "
            "WHERE seq = 2"
        )
    async with uow() as tx:
        result = await tx.audit.verify()
    assert (result.valid, result.broken_at, result.checked) == (False, 2, 2)


async def test_unreadable_audit_row_is_a_break(db_url: str, uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        for n in range(1, 3):
            await tx.audit.append(event(n))
        await tx.commit()
    path = db_url.split("///", 1)[1]
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        conn.execute("DROP TRIGGER audit_log_no_update")
        conn.execute("UPDATE audit_log SET data_json = '{broken' WHERE seq = 2")
    async with uow() as tx:
        result = await tx.audit.verify()
    assert (result.valid, result.broken_at, result.checked) == (False, 2, 2)


async def test_audit_verify_walks_batches(
    db_url: str, uow: SqlUnitOfWorkFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repositories, "VERIFY_BATCH", 2)
    async with uow() as tx:
        for n in range(1, 6):
            await tx.audit.append(event(n))
        await tx.commit()
    async with uow(read_only=True) as tx:
        result = await tx.audit.verify()
    assert (result.valid, result.checked, result.head and result.head.seq) == (True, 5, 5)
    path = db_url.split("///", 1)[1]
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        conn.execute("DROP TRIGGER audit_log_no_update")
        conn.execute("UPDATE audit_log SET actor = 'agent:other' WHERE seq = 4")
    async with uow(read_only=True) as tx:
        result = await tx.audit.verify()
    assert (result.valid, result.broken_at, result.checked) == (False, 4, 4)


async def test_read_only_unit_of_work_does_not_block_writers(
    uow: SqlUnitOfWorkFactory,
) -> None:
    async with uow() as tx:
        await tx.audit.append(event(1))
        await tx.commit()
    async with uow(read_only=True) as reader:
        assert await reader.audit.count(AuditFilter()) == 1
        async with asyncio.timeout(2), uow() as writer:
            await writer.audit.append(event(2))
            await writer.commit()
        assert await reader.audit.count(AuditFilter()) == 1
        with pytest.raises(RuntimeError, match="read-only"):
            await reader.commit()
    async with uow(read_only=True) as reader:
        assert await reader.audit.count(AuditFilter()) == 2


@pytest.mark.parametrize("backend", ["sql", "fake"])
async def test_withdrawn_requests_count_as_pending_until_expiry(
    uow: SqlUnitOfWorkFactory, backend: str
) -> None:
    factory = uow if backend == "sql" else InMemoryUnitOfWorkFactory()
    later = DEFAULT_NOW + timedelta(seconds=600)
    asked = Decision(Effect.REQUIRE_APPROVAL, ("transfer-large",), ("big",))
    cancelled = {"status": IntentStatus.CANCELLED, "decision": asked, "expires_at": later}
    async with factory() as tx:
        for n, changes in enumerate(
            [
                {"status": IntentStatus.PENDING_APPROVAL, "decision": asked},
                cancelled,
                {**cancelled, "expires_at": DEFAULT_NOW},
                {**cancelled, "decision": Decision(Effect.ALLOW, ("transfer-allow",), ("ok",))},
                {**cancelled, "decided_by": "admin:ops"},
                {"status": IntentStatus.PENDING_APPROVAL, "decision": asked, "agent_id": "b"},
            ],
            start=1,
        ):
            await tx.intents.add(make_intent(f"int_{n:06d}", **changes))
        await tx.commit()

    async with factory() as tx:
        assert await tx.intents.count_pending("demo-agent", DEFAULT_NOW) == 2
        assert await tx.intents.count_pending("demo-agent", later) == 1
        # С отметкой сброса отозванные считаются только новые, ждущие — все.
        assert await tx.intents.count_pending("demo-agent", DEFAULT_NOW, DEFAULT_NOW) == 1


async def test_counts(uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        await tx.intents.add(make_intent("int_000001"))
        await tx.intents.add(make_intent("int_000002"))
        await tx.intents.add(make_intent("int_000003", status=IntentStatus.DENIED))
        await tx.intents.add(make_intent("int_000004", status=IntentStatus.PENDING_APPROVAL))
        other = make_intent("int_000005", status=IntentStatus.PENDING_APPROVAL, agent_id="b")
        await tx.intents.add(other)
        for n in range(1, 4):
            await tx.audit.append(event(n))
        await tx.commit()
    async with uow() as tx:
        assert await tx.intents.count_by_status() == {
            IntentStatus.APPROVED: 2,
            IntentStatus.DENIED: 1,
            IntentStatus.PENDING_APPROVAL: 2,
        }
        assert await tx.intents.count_pending("demo-agent", DEFAULT_NOW) == 1
        assert await tx.operations.count_by_status() == {}
        assert await tx.audit.count(AuditFilter()) == 3
        assert await tx.audit.count(AuditFilter(events=(AuditEventType.AGENT_REQUEST,))) == 3
        assert await tx.audit.count(AuditFilter(events=(AuditEventType.AUTH_FAILED,))) == 0


async def test_telegram_messages(db_url: str, uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        await tx.intents.add(make_intent())
        await tx.commit()
    engine = create_engine(db_url)
    try:
        store = SqlTelegramMessages(engine)
        first, second = CardKey("int_000001", 11), CardKey("int_000001", 22)
        card = SentCard(501, "pending", remind_at=DEFAULT_NOW, reminder_id=7)
        await store.save(first, card)
        await store.save(second, SentCard(502, "pending"))
        await store.save(second, SentCard(503, "approved"))
        assert await store.sent(first) == card
        assert await store.sent(second) == SentCard(503, "approved")
        await store.forget(first)
        assert await store.sent(first) is None
        with pytest.raises(IntegrityError):
            await store.save(CardKey("int_missing", 11), card)
    finally:
        await engine.dispose()


def test_telegram_migration_round_trip(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db"
    path = tmp_path / "gateway.db"
    upgrade(url)
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        conn.execute(
            "INSERT INTO intents (id, agent_id, action, params_json, params_hash, status,"
            " decision_json, preview_json, risk_json, created_at, updated_at)"
            " VALUES ('int_1', 'a', 'bank.transfer', '{}', 'h', 'pending_approval',"
            " '{}', '{}', '{}', 't', 't')"
        )
        conn.execute(
            "INSERT INTO telegram_messages (intent_id, chat_id, message_id, shown)"
            " VALUES ('int_1', 11, 1, ''), ('int_1', 22, 2, '')"
        )
    command.downgrade(alembic_config(url), "0001")
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        assert conn.execute("SELECT chat_id FROM telegram_messages").fetchall() == [(11,)]
    upgrade(url)
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        # Карточка ждущей заявки получает пустую отметку и будет перерисована.
        assert conn.execute("SELECT shown FROM telegram_messages").fetchall() == [("",)]
        conn.execute(
            "INSERT INTO telegram_messages (intent_id, chat_id, message_id, shown)"
            " VALUES ('int_1', 22, 2, '')"
        )
        assert conn.execute("SELECT COUNT(*) FROM telegram_messages").fetchone() == (2,)


def test_interrupted_migration_leaves_schema_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db"
    path = tmp_path / "gateway.db"
    upgrade(url, "0001")

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("power loss")

    monkeypatch.setattr(op, "drop_table", crash)
    with pytest.raises(RuntimeError, match="power loss"):
        upgrade(url)
    monkeypatch.undo()
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "telegram_messages_old" not in tables
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == ("0001",)
    upgrade(url)


async def test_key_value(uow: SqlUnitOfWorkFactory) -> None:
    async with uow() as tx:
        assert await tx.kv.get("cursor:bank") is None
        await tx.kv.set("cursor:bank", "evt-1")
        await tx.kv.set("cursor:bank", "evt-2")
        await tx.commit()
    async with uow() as tx:
        assert await tx.kv.get("cursor:bank") == "evt-2"
