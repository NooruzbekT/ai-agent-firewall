from __future__ import annotations

import pytest

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import AgentContext
from aff.gateway.application.rate_limit import (
    ANONYMOUS_BURST,
    REPORT_SECONDS,
    Limit,
    RequestRateLimit,
)
from aff.gateway.domain.errors import RateLimitedError
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.uow import InMemoryUnitOfWorkFactory

AGENT = AgentContext(agent_id="demo")


class Env:
    def __init__(self, limit: Limit) -> None:
        self.time = 0.0
        self.uow = InMemoryUnitOfWorkFactory()
        self.limit = RequestRateLimit(
            uow=self.uow,
            audit=AuditWriter(FixedClock(), SeqIdGenerator()),
            agent=limit,
            now=lambda: self.time,
        )

    async def refused(self, calls: int, ctx: AgentContext | None = AGENT) -> int:
        refused = 0
        for _ in range(calls):
            try:
                await self.limit.admit(ctx)
            except RateLimitedError:
                refused += 1
        return refused

    def audited(self) -> list[tuple[str, object]]:
        return [(r.event.actor, r.event.data["refused"]) for r in self.uow.store.audit]


@pytest.fixture
def env() -> Env:
    return Env(Limit(rate=2.0, burst=3))


async def test_burst_then_steady_rate(env: Env) -> None:
    assert await env.refused(5) == 2
    env.time = 0.5
    assert await env.refused(2) == 1
    env.time = 1000.0
    assert await env.refused(4) == 1


async def test_retry_after_is_when_the_next_call_passes() -> None:
    env = Env(Limit(rate=0.1, burst=1))
    await env.limit.admit(AGENT)
    env.time = 2.5

    with pytest.raises(RateLimitedError) as raised:
        await env.limit.admit(AGENT)

    assert raised.value.retry_after == 8
    env.time += raised.value.retry_after
    assert await env.refused(1) == 0


async def test_callers_do_not_share_a_bucket(env: Env) -> None:
    await env.refused(10)
    assert await env.refused(3, AgentContext(agent_id="other")) == 0
    assert await env.refused(3, AgentContext(agent_id="anonymous")) == 0
    assert await env.refused(ANONYMOUS_BURST + 1, None) == 1
    assert env.limit.refused == {"agent:demo": 7, "anonymous": 1}


async def test_flood_is_audited_as_a_digest(env: Env) -> None:
    await env.refused(103)
    assert env.audited() == [("agent:demo", 1)]

    await env.limit.flush()
    assert len(env.audited()) == 1
    env.time = REPORT_SECONDS
    await env.limit.flush()
    await env.limit.flush()
    assert env.audited() == [("agent:demo", 1), ("agent:demo", 99)]


async def test_lost_digest_is_written_later(env: Env) -> None:
    env.uow.failing_commits = 1
    assert await env.refused(4) == 1
    assert env.audited() == []

    env.time = REPORT_SECONDS
    await env.limit.flush()

    assert env.audited() == [("agent:demo", 1)]
