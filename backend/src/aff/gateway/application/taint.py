from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta

from aff.gateway.application.dto import AgentContext
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork

KEY_PREFIX = "taint:"
UNKNOWN_SOURCE = "unknown"


class SessionTaint:
    """Пишется в той же транзакции, что и запись чтения в журнал. Сеанс задаёт рантайм агента
    (`X-Agent-Session`), не модель: метка защищает от инъекции в данных, не от агента,
    подменяющего сеанс."""

    def __init__(self, *, clock: Clock, ttl: timedelta) -> None:
        self._clock = clock
        self._ttl = ttl

    async def mark(self, uow: UnitOfWork, ctx: AgentContext, sources: Sequence[str]) -> None:
        if not sources:
            return
        now = self._clock.now()
        merged = sorted({*await self._active(uow, ctx, now), *sources})
        until = now + self._ttl
        value = {"sources": merged, "until": until.isoformat()}
        await uow.kv.set(_key(ctx), json.dumps(value), expires_at=until)

    async def sources(self, uow: UnitOfWork, ctx: AgentContext) -> tuple[str, ...]:
        return await self._active(uow, ctx, self._clock.now())

    @staticmethod
    async def _active(uow: UnitOfWork, ctx: AgentContext, now: datetime) -> tuple[str, ...]:
        raw = await uow.kv.get(_key(ctx))
        if raw is None:
            return ()
        try:
            value = json.loads(raw)
            until = datetime.fromisoformat(value["until"])
            if not isinstance(value["sources"], list):
                raise TypeError("sources")
            sources = tuple(str(s) for s in value["sources"])
            active = until > now
        except (ValueError, KeyError, TypeError):
            # Испорченная запись не снимает метку: лучше лишний раз спросить человека.
            return (UNKNOWN_SOURCE,)
        if not active:
            return ()
        # mark() пустых списков не пишет: живая запись без источников — тоже порча.
        return sources or (UNKNOWN_SOURCE,)


def _key(ctx: AgentContext) -> str:
    return f"{KEY_PREFIX}{ctx.agent_id}:{ctx.session}"
