from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass

from aff.gateway.application.admin.probe import probe
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.domain.entities.audit_event import (
    AuditEventType,
    ChainHead,
    ChainVerification,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry, ResourceReader
from aff.gateway.domain.ports.repositories import AuditFilter
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.shared.jsontypes import JsonObject


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    connector: str
    resource: str
    data: JsonObject | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Summary:
    agent_requests: int
    intents: Mapping[IntentStatus, int]
    operations: Mapping[OperationStatus, int]
    audit: ChainVerification
    resources: tuple[ResourceSnapshot, ...]
    bypass_attempts: int = 0


class GetSummary:
    """Дашборд опрашивает это раз в несколько секунд, поэтому цепочка аудита проверяется
    инкрементально от последней проверенной этим процессом записи; полная перепроверка —
    `/admin/audit/verify`.
    """

    def __init__(
        self, *, uow: UnitOfWorkFactory, registry: ConnectorRegistry, integrity: AuditIntegrity
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._integrity = integrity
        self._checkpoint: ChainHead | None = None

    async def __call__(self) -> Summary:
        async with self._uow(read_only=True) as uow:
            requests = await uow.audit.count(AuditFilter(events=(AuditEventType.AGENT_REQUEST,)))
            bypass = await uow.audit.count(
                AuditFilter(events=(AuditEventType.BYPASS_ATTEMPT_BLOCKED,))
            )
            intents = await uow.intents.count_by_status()
            operations = await uow.operations.count_by_status()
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
            requests, intents, operations, audit, tuple(resources), bypass_attempts=bypass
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
