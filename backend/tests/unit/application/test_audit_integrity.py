from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.domain.entities.audit_event import AuditAnchor, AuditEventType
from aff.gateway.domain.services.audit_chain import GENESIS_HASH
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.uow import TEST_AUDIT_CHAIN, InMemoryAnchorStore, InMemoryUnitOfWorkFactory


class Env:
    def __init__(self) -> None:
        self.clock = FixedClock()
        self.uow = InMemoryUnitOfWorkFactory()
        self.anchors = InMemoryAnchorStore()
        self.integrity = self.restart()
        self._writer = AuditWriter(self.clock, SeqIdGenerator())

    def restart(self) -> AuditIntegrity:
        self.integrity = AuditIntegrity(
            uow=self.uow, chain=TEST_AUDIT_CHAIN, anchors=self.anchors, clock=self.clock
        )
        return self.integrity

    async def append(self, n: int = 1) -> None:
        for _ in range(n):
            async with self.uow() as tx:
                await self._writer.write(tx, AuditEventType.AGENT_REQUEST, actor="agent:x", data={})
                await tx.commit()

    async def verify(self) -> tuple[bool, int | None, bool]:
        result = await self.integrity.verify()
        return result.valid, result.broken_at, result.anchor_mismatch

    def seqs(self) -> list[int]:
        return [a.seq for a in self.anchors.anchors]


@pytest.fixture
async def env() -> Env:
    env = Env()
    await env.integrity.start()
    return env


async def test_empty_journal_gets_a_genesis_anchor(env: Env) -> None:
    assert [(a.seq, a.hash) for a in env.anchors.anchors] == [(0, GENESIS_HASH)]
    await env.integrity.start()
    await env.integrity.anchor()
    assert env.seqs() == [0]
    assert await env.verify() == (True, None, False)


async def test_anchors_the_head_once(env: Env) -> None:
    await env.append(3)
    await env.integrity.anchor()
    await env.integrity.anchor()
    assert env.anchors.anchors[-1].hash == env.uow.store.audit[2].hash
    assert env.seqs() == [0, 3]

    await env.append(2)
    await env.integrity.anchor()
    assert env.seqs() == [0, 3, 5]
    assert await env.verify() == (True, None, False)


async def test_records_before_the_first_anchor_are_not_a_mismatch(env: Env) -> None:
    await env.append(2)
    assert await env.verify() == (True, None, False)


async def test_truncated_tail_is_detected(env: Env) -> None:
    await env.append(5)
    await env.integrity.anchor()
    del env.uow.store.audit[3:]

    assert await env.verify() == (False, 5, True)


async def test_tail_regrown_after_truncation_is_detected(env: Env) -> None:
    """Удалённые записи нельзя «заменить» новыми с теми же seq: их хеши другие."""
    await env.append(5)
    await env.integrity.anchor()
    del env.uow.store.audit[3:]
    env.clock.advance(1)
    await env.append(2)

    assert await env.verify() == (False, 5, True)


async def test_no_new_anchor_after_a_mismatch(env: Env) -> None:
    await env.append(5)
    await env.integrity.anchor()
    del env.uow.store.audit[3:]
    await env.append(4)

    await env.integrity.anchor()

    assert env.seqs() == [0, 5]
    assert (await env.verify())[0] is False


async def test_forged_anchor_is_a_mismatch(env: Env) -> None:
    await env.append(2)
    await env.integrity.anchor()
    env.anchors.anchors[-1] = replace(env.anchors.anchors[-1], mac="0" * 64)

    assert await env.verify() == (False, None, True)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda anchors: anchors.clear(),
        lambda anchors: anchors.pop(),
    ],
    ids=["file-deleted", "rolled-back"],
)
async def test_anchor_file_tampering_hides_no_truncation(
    env: Env, tamper: Callable[[list[AuditAnchor]], object]
) -> None:
    await env.append(20)
    await env.integrity.anchor()
    del env.uow.store.audit[8:]
    tamper(env.anchors.anchors)

    assert await env.verify() == (False, None, True)
    await env.integrity.anchor()
    assert env.seqs()[-1:] != [8]


async def test_deleted_anchor_file_is_detected_after_restart(env: Env) -> None:
    await env.append(3)
    await env.integrity.anchor()
    env.anchors.anchors.clear()

    integrity = env.restart()
    await integrity.start()

    assert env.anchors.anchors == []
    assert await env.verify() == (False, None, True)


async def test_anchor_written_during_verification_is_not_a_mismatch(env: Env) -> None:
    """Якорь читается до снимка БД: свежий якорь не указывает на запись вне снимка."""
    await env.append(2)
    await env.integrity.anchor()
    original = env.anchors.latest

    async def latest_then_anchor() -> AuditAnchor | None:
        anchor = await original()
        await env.append(1)
        env.anchors.latest = original  # type: ignore[method-assign]
        await env.integrity.anchor()
        return anchor

    env.anchors.latest = latest_then_anchor  # type: ignore[method-assign]

    assert await env.verify() == (True, None, False)
    assert env.seqs() == [0, 2, 3]
