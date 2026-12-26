from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from aff.gateway.application.audit import UNKNOWN_ACTOR, AuditWriter
from aff.gateway.application.dto import AgentContext
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import ErrorCode, RateLimitedError
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.jsontypes import JsonObject
from aff.shared.logging import get_logger

_log = get_logger(__name__)
ANONYMOUS = "anonymous"
# Каждый вызов с неверным ключом — запись в журнал, который не очистить.
ANONYMOUS_RATE = 1.0
ANONYMOUS_BURST = 30
REPORT_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class Limit:
    rate: float
    burst: int


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated: float


class TokenBuckets:
    """Пополнение считается при обращении: `tokens + прошло * rate`, не больше `burst`. Память
    процесса: шлюз работает одним процессом (блокировку записи держит SQLite)."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._buckets: dict[str, _Bucket] = {}

    def take(self, key: str, limit: Limit) -> float:
        """0 — запрос пропущен, иначе через сколько секунд появится место."""
        now = self._now()
        bucket = self._buckets.setdefault(key, _Bucket(limit.burst, now))
        bucket.tokens = min(limit.burst, bucket.tokens + (now - bucket.updated) * limit.rate)
        bucket.updated = now
        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return 0.0
        return (1 - bucket.tokens) / limit.rate


class RequestRateLimit:
    """Отказы журналируются сводкой: первый — сразу, остальные — не чаще раза в минуту."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        agent: Limit,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._agent = agent
        self._anonymous = Limit(ANONYMOUS_RATE, ANONYMOUS_BURST)
        self._now = now
        self._buckets = TokenBuckets(now)
        self._refused: Counter[str] = Counter()
        self._pending: Counter[str] = Counter()
        self._reported: dict[str, float] = {}

    @property
    def refused(self) -> Mapping[str, int]:
        return self._refused

    async def admit(self, ctx: AgentContext | None) -> None:
        """None — вызывающий без верного ключа: все такие делят одно ведро."""
        key = ctx.agent_id if ctx is not None else ANONYMOUS
        # Префикс: агента могли назвать anonymous.
        bucket = f"agent:{key}" if ctx is not None else key
        wait = self._buckets.take(bucket, self._agent if ctx is not None else self._anonymous)
        if not wait:
            return
        self._refused[bucket] += 1
        self._pending[bucket] += 1
        await self._report(bucket)
        raise RateLimitedError(retry_after=max(1, math.ceil(wait)))

    async def flush(self) -> None:
        """Фоновая задача: иначе хвост потока, после которого запросов нет, не записался бы."""
        for bucket in list(self._pending):
            await self._report(bucket)

    async def _report(self, bucket: str) -> None:
        last = self._reported.get(bucket)
        now = self._now()
        if last is not None and now - last < REPORT_SECONDS:
            return
        # До первого await: параллельные отказы не должны записать одну сводку дважды.
        refused = self._pending.pop(bucket, 0)
        self._reported[bucket] = now
        try:
            await self._write(bucket, refused)
        except Exception:
            self._pending[bucket] += refused
            _log.exception("rate_limit_not_audited", bucket=bucket, refused=refused)

    async def _write(self, bucket: str, refused: int) -> None:
        outcome = str(ErrorCode.RATE_LIMITED)
        data: JsonObject = {"refused": refused}
        async with self._uow() as uow:
            if bucket == ANONYMOUS:
                await self._audit.write(
                    uow,
                    AuditEventType.AUTH_FAILED,
                    actor=UNKNOWN_ACTOR,
                    data={"reason": outcome, **data},
                )
            else:
                ctx = AgentContext(agent_id=bucket.removeprefix("agent:"))
                await self._audit.agent_request(uow, ctx, "*", outcome, data=data)
            await uow.commit()
