from __future__ import annotations

import asyncio
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

from aff.gateway.application.admin.probe import probe
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.domain.entities.audit_event import (
    AuditEventType,
    ChainHead,
    ChainVerification,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry, ResourceReader
from aff.gateway.domain.ports.repositories import AuditFilter, HumanDecision
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.shared.jsontypes import JsonObject


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    connector: str
    resource: str
    data: JsonObject | None
    error: str | None = None


APPROVAL_STATS_WINDOW = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class ApprovalStats:
    """Усталость от одобрений (AWS Agentic AI Lens, AGENTSEC07): почти 100% одобрений
    и решения за секунды."""

    decided: int = 0
    approved: int = 0
    rejected: int = 0
    approval_rate: float | None = None
    median_decision_seconds: float | None = None

    @classmethod
    def of(cls, decisions: Sequence[HumanDecision]) -> ApprovalStats:
        if not decisions:
            return cls()
        rejected = sum(d.rejected for d in decisions)
        approved = len(decisions) - rejected
        seconds = [(d.decided_at - d.created_at).total_seconds() for d in decisions]
        return cls(
            decided=len(decisions),
            approved=approved,
            rejected=rejected,
            approval_rate=round(approved / len(decisions), 3),
            median_decision_seconds=round(statistics.median(seconds), 1),
        )


@dataclass(frozen=True, slots=True)
class Summary:
    agent_requests: int
    intents: Mapping[IntentStatus, int]
    operations: Mapping[OperationStatus, int]
    audit: ChainVerification
    resources: tuple[ResourceSnapshot, ...]
    bypass_attempts: int = 0
    approvals: ApprovalStats = ApprovalStats()


class GetSummary:
    """Дашборд опрашивает это раз в несколько секунд, поэтому цепочка аудита проверяется
    инкрементально от последней проверенной этим процессом записи; полная перепроверка —
    `/admin/audit/verify`.
    """

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        integrity: AuditIntegrity,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._integrity = integrity
        self._clock = clock
        self._checkpoint: ChainHead | None = None

    async def __call__(self) -> Summary:
        async with self._uow(read_only=True) as uow:
            requests = await uow.audit.count(AuditFilter(events=(AuditEventType.AGENT_REQUEST,)))
            bypass = await uow.audit.count(
                AuditFilter(events=(AuditEventType.BYPASS_ATTEMPT_BLOCKED,))
            )
            intents = await uow.intents.count_by_status()
            operations = await uow.operations.count_by_status()
            decisions = await uow.intents.human_decisions(self._clock.now() - APPROVAL_STATS_WINDOW)
        audit = await self._integrity.verify(after=self._checkpoint)
        self._advance(audit)
        # Целевые системы читаются вне транзакции.
        resources = await asyncio.gather(
            *(
                self._read(reader, connector, name)
                for connector, reader in self._readers()
                for name in (r.name for r in reader.resources())
            )
        )
        return Summary(
            requests,
            intents,
            operations,
            audit,
            tuple(resources),
            bypass_attempts=bypass,
            approvals=ApprovalStats.of(decisions),
        )

    def _advance(self, audit: ChainVerification) -> None:
        head, current = audit.head, self._checkpoint
        if audit.valid and head is not None and (current is None or head.seq > current.seq):
            self._checkpoint = head

    def _readers(self) -> list[tuple[str, ResourceReader]]:
        return [(c.name, c) for c in self._registry.all() if isinstance(c, ResourceReader)]

    @staticmethod
    async def _read(reader: ResourceReader, connector: str, name: str) -> ResourceSnapshot:
        data, error = await probe(
            reader.read_resource(name), "resource", connector=connector, resource=name
        )
        return ResourceSnapshot(connector, name, data, error)
