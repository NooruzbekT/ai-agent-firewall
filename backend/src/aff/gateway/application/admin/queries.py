from __future__ import annotations

from dataclasses import dataclass

from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.domain.entities.audit_event import AuditRecord, ChainVerification
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.errors import IntentNotFoundError
from aff.gateway.domain.ports.repositories import (
    AuditFilter,
    IntentFilter,
    OperationFilter,
    Page,
)
from aff.gateway.domain.ports.uow import UnitOfWorkFactory


@dataclass(frozen=True, slots=True)
class IntentDetails:
    intent: Intent
    operation: Operation | None


class AdminQueries:
    """Только чтение для дашборда; в аудит не пишется: ничего не меняет."""

    def __init__(self, *, uow: UnitOfWorkFactory, integrity: AuditIntegrity) -> None:
        self._uow = uow
        self._integrity = integrity

    async def list_intents(self, flt: IntentFilter, cursor: str | None, limit: int) -> Page[Intent]:
        async with self._uow(read_only=True) as uow:
            return await uow.intents.list(flt, cursor, limit)

    async def get_intent(self, intent_id: str) -> IntentDetails:
        async with self._uow(read_only=True) as uow:
            intent = await uow.intents.get(intent_id)
            if intent is None:
                raise IntentNotFoundError(details={"intent_id": intent_id})
            return IntentDetails(intent, await uow.operations.get_by_intent(intent_id))

    async def list_operations(
        self, flt: OperationFilter, cursor: str | None, limit: int
    ) -> Page[Operation]:
        async with self._uow(read_only=True) as uow:
            return await uow.operations.list(flt, cursor, limit)

    async def list_audit(
        self, flt: AuditFilter, cursor: str | None, limit: int
    ) -> Page[AuditRecord]:
        async with self._uow(read_only=True) as uow:
            return await uow.audit.list(flt, cursor, limit)

    async def verify_audit(self) -> ChainVerification:
        return await self._integrity.verify()
