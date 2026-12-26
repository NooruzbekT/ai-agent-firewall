from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from aff.gateway.application import audit_integrity
from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.audit_monitor import AuditMonitor
from aff.gateway.domain.entities.audit_event import (
    AuditEventType,
    AuditProblem,
    ChainHead,
    ChainVerification,
)
from tests.fakes.connectors import FakeNotifier
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.uow import TEST_AUDIT_CHAIN, InMemoryAnchorStore, InMemoryUnitOfWorkFactory

FULL_EVERY = timedelta(minutes=10)


class Env:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.uow = InMemoryUnitOfWorkFactory()
        self.notifier = FakeNotifier()
        self.integrity = AuditIntegrity(
            uow=self.uow,
            chain=TEST_AUDIT_CHAIN,
            anchors=InMemoryAnchorStore.with_genesis(),
            clock=self.clock,
        )
        self.monitor = AuditMonitor(
            uow=self.uow,
            integrity=self.integrity,
            notifier=self.notifier,
            clock=self.clock,
            full_every=FULL_EVERY,
        )
        self._writer = AuditWriter(self.clock, SeqIdGenerator())

    async def append(self, n: int) -> None:
        for _ in range(n):
            async with self.uow() as tx:
                await self._writer.write(tx, AuditEventType.AGENT_REQUEST, actor="agent:x")
                await tx.commit()

    def tamper(self, index: int, actor: str = "admin") -> None:
        record = self.uow.store.audit[index]
        self.uow.store.audit[index] = replace(record, event=replace(record.event, actor=actor))

    @asynccontextmanager
    async def full_check_running(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> AsyncIterator[asyncio.Task[ChainVerification]]:
        """Полная проверка остановлена на сверке строк; при выходе — продолжается."""
        started, released = asyncio.Event(), asyncio.Event()
        compare = audit_integrity._compare_state

        async def slow(*args: Any) -> Any:
            started.set()
            await released.wait()
            return await compare(*args)

        with monkeypatch.context() as patched:
            patched.setattr(audit_integrity, "_compare_state", slow)
            full = asyncio.create_task(self.integrity.verify())
            await started.wait()
            yield full
            released.set()
            await asyncio.wait([full])


@pytest.fixture
def env() -> Env:
    return Env()


async def crash(*_: object) -> None:
    raise RuntimeError("disk")


def crash_full(verify: Callable[..., Awaitable[ChainVerification]]) -> object:
    async def patched(after: ChainHead | None, *, with_state: bool) -> ChainVerification:
        if with_state:
            raise RuntimeError("disk")
        return await verify(after, with_state=with_state)

    return patched


async def test_old_record_is_found_by_the_next_full_check(env: Env) -> None:
    await env.append(3)
    assert (await env.monitor()).valid
    env.tamper(0)

    env.clock.advance(FULL_EVERY.total_seconds() - 1)
    assert (await env.monitor()).valid
    assert env.notifier.alerts == []

    env.clock.advance(1)
    assert (await env.monitor()).broken_at == 1
    assert env.notifier.alerts == ["Журнал нарушен: запись изменена или удалена"]


async def test_new_record_is_found_without_a_full_check(env: Env) -> None:
    await env.append(2)
    await env.monitor()
    await env.append(1)
    env.tamper(2)

    assert (await env.monitor()).broken_at == 3
    assert len(env.notifier.alerts) == 1


async def test_same_violation_alerts_once(env: Env) -> None:
    await env.append(3)
    env.tamper(2)
    for _ in range(3):
        await env.monitor()
        env.clock.advance(FULL_EVERY.total_seconds())
    assert len(env.notifier.alerts) == 1

    env.tamper(0)
    await env.monitor()
    assert len(env.notifier.alerts) == 2


async def test_found_violation_stays_visible_between_full_checks(env: Env) -> None:
    await env.append(3)
    await env.monitor()
    env.tamper(0)
    assert not (await env.integrity.verify()).valid

    await env.append(1)

    assert (await env.integrity.check()).broken_at == 1


@pytest.mark.parametrize("verified_before", [True, False])
async def test_running_check_is_not_a_violation(
    env: Env, monkeypatch: pytest.MonkeyPatch, verified_before: bool
) -> None:
    await env.append(3)
    if verified_before:
        assert (await env.monitor()).valid
    verified_at = env.integrity.verified_at

    async with env.full_check_running(monkeypatch) as full:
        for read in (env.integrity.status, env.integrity.check):
            result = await read()
            assert (result.valid, result.problem) == (True, None)
        if verified_before:
            assert (await env.monitor()).valid
        assert env.integrity.verified_at == verified_at

    assert full.result().valid
    assert env.notifier.alerts == []


async def test_found_violation_is_held_during_the_next_check(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.append(3)
    env.tamper(0)
    await env.monitor()
    env.tamper(0, actor="agent:x")

    async with env.full_check_running(monkeypatch):
        assert (await env.integrity.status()).broken_at == 1

    assert (await env.integrity.status()).valid


async def test_earlier_check_does_not_overwrite_a_later_one(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.append(3)
    async with env.full_check_running(monkeypatch):
        env.tamper(0)
        later = asyncio.create_task(env.monitor())
        for _ in range(20):
            await asyncio.sleep(0)

    assert (await later).broken_at == 1
    assert (await env.integrity.status()).broken_at == 1


async def test_cancelled_check_is_not_a_violation(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.append(3)
    await env.monitor()

    async with env.full_check_running(monkeypatch) as full:
        full.cancel()

    assert full.cancelled()
    assert (await env.integrity.status()).valid
    assert (await env.monitor()).valid
    assert env.notifier.alerts == []


async def test_failed_check_is_told_from_a_violation(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.append(3)
    await env.monitor()
    with monkeypatch.context() as patched:
        patched.setattr(audit_integrity, "_compare_state", crash)
        with pytest.raises(RuntimeError):
            await env.integrity.verify()

    assert (await env.integrity.status()).problem is AuditProblem.NOT_CONFIRMED
    # После сбоя фоновая проверка сразу полная, срока не ждёт.
    assert (await env.monitor()).valid
    assert (await env.integrity.status()).valid
    assert env.notifier.alerts == []


async def test_failed_check_does_not_hide_a_known_violation(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.append(3)
    await env.monitor()
    env.tamper(0)
    await env.integrity.verify()
    monkeypatch.setattr(env.integrity, "_verify", crash_full(env.integrity._verify))
    with pytest.raises(RuntimeError):
        await env.integrity.verify()

    assert (await env.integrity.status()).problem is AuditProblem.CHAIN
