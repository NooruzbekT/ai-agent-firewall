from __future__ import annotations

import asyncio
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from aff.gateway.application.admin.probe import read_all
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.domain.entities.audit_event import AuditEventType, ChainVerification
from aff.gateway.domain.ports.connector import ConnectorRegistry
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
    """Признак усталости от одобрений: почти 100% одобрений и решения за секунды."""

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
    audit_verified_at: datetime | None = None


class GetSummary:
    """Дашборд опрашивает это раз в несколько секунд, поэтому журнал проверяется только с
    последней проверенной записи; полная проверка — в фоне и в `/admin/audit/verify`.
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

    async def __call__(self) -> Summary:
        async with self._uow(read_only=True) as uow:
            requests = await uow.audit.count(AuditFilter(events=(AuditEventType.AGENT_REQUEST,)))
            bypass = await uow.audit.count(
                AuditFilter(events=(AuditEventType.BYPASS_ATTEMPT_BLOCKED,))
            )
            intents = await uow.intents.count_by_status()
            operations = await uow.operations.count_by_status()
            decisions = await uow.intents.human_decisions(self._clock.now() - APPROVAL_STATS_WINDOW)
        audit = await self._integrity.status()
        connectors = self._registry.all()
        read = await asyncio.gather(*(read_all(c) for c in connectors))
        resources = tuple(
            ResourceSnapshot(connector.name, *resource)
            for connector, found in zip(connectors, read, strict=True)
            for resource in found
        )
        return Summary(
            requests,
            intents,
            operations,
            audit,
            resources,
            bypass_attempts=bypass,
            approvals=ApprovalStats.of(decisions),
            audit_verified_at=self._integrity.verified_at,
        )
