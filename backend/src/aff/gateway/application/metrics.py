from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field

from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.rate_limit import RequestRateLimit
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus

E = AuditEventType


@dataclass(frozen=True, slots=True)
class Sample:
    value: float
    labels: Mapping[str, str] = field(default_factory=dict)
    suffix: str = ""


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    kind: str
    help: str
    samples: tuple[Sample, ...]


class CollectMetrics:
    """Счётчики берутся из журнала и таблиц при опросе, перезапуск их не обнуляет; кроме
    `aff_rate_limited_total`, он в памяти процесса."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        integrity: AuditIntegrity,
        rate_limit: RequestRateLimit,
        delivery: Callable[[], Awaitable[Mapping[str, int]]] | None = None,
    ) -> None:
        self._uow = uow
        self._integrity = integrity
        self._rate_limit = rate_limit
        self._delivery = delivery

    async def __call__(self) -> tuple[Metric, ...]:
        async with self._uow(read_only=True) as uow:
            events = await uow.audit.count_by_event()
            intents = await uow.intents.count_by_status()
            operations = await uow.operations.count_by_status()
        audit = await self._integrity.status()
        metrics = [
            Metric(
                "aff_decisions_total",
                "counter",
                "Решения по заявкам",
                _by("effect", ((e, _decisions(events, e)) for e in Effect)),
            ),
            Metric(
                "aff_audit_events_total",
                "counter",
                "Записи журнала по событиям",
                _by("event", ((e, events.get(e, 0)) for e in AuditEventType)),
            ),
            Metric(
                "aff_intents",
                "gauge",
                "Заявки по статусам; ждут человека — pending_approval",
                _by("status", ((s, intents.get(s, 0)) for s in IntentStatus)),
            ),
            Metric(
                "aff_operations",
                "gauge",
                "Операции по статусам; исход не подтверждён — unknown",
                _by("status", ((s, operations.get(s, 0)) for s in OperationStatus)),
            ),
            Metric("aff_audit_valid", "gauge", "1 — журнал цел", (Sample(float(audit.valid)),)),
            Metric(
                "aff_rate_limited_total",
                "counter",
                "Запросы, отклонённые лимитом частоты после запуска процесса",
                _by("caller", self._rate_limit.refused.items()),
            ),
        ]
        if self._delivery is not None:
            metrics.append(
                Metric(
                    "aff_notifications",
                    "gauge",
                    "Уведомления операторам по состоянию доставки",
                    _by("state", (await self._delivery()).items()),
                )
            )
        return tuple(metrics)


def _by(label: str, counts: Iterable[tuple[str, int]]) -> tuple[Sample, ...]:
    return tuple(Sample(count, {label: str(key)}) for key, count in counts)


def _decisions(events: Mapping[AuditEventType, int], effect: Effect) -> int:
    match effect:
        case Effect.DENY:
            return events.get(E.INTENT_DENIED, 0)
        case Effect.REQUIRE_APPROVAL:
            return events.get(E.APPROVAL_REQUESTED, 0)
        case Effect.ALLOW:
            # Токен выдаётся и после одобрения человеком.
            return events.get(E.TOKEN_ISSUED, 0) - events.get(E.APPROVAL_GRANTED, 0)
