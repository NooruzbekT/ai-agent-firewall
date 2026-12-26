from __future__ import annotations

from aff.gateway.application.dto import AgentContext
from aff.gateway.domain.entities.audit_event import AuditEvent, AuditEventType, AuditRecord
from aff.gateway.domain.ports.system import Clock, IdGenerator
from aff.gateway.domain.ports.uow import UnitOfWork
from aff.shared.ids import IdPrefix
from aff.shared.jsontypes import JsonObject

GATEWAY_ACTOR = "gateway"
ADMIN_ACTOR = "web:admin"
UNKNOWN_ACTOR = "unknown"


class AuditWriter:
    def __init__(self, clock: Clock, ids: IdGenerator) -> None:
        self._clock = clock
        self._ids = ids

    async def write(
        self,
        uow: UnitOfWork,
        event: AuditEventType,
        *,
        actor: str,
        data: JsonObject | None = None,
        agent_id: str | None = None,
        intent_id: str | None = None,
        operation_id: str | None = None,
        request_id: str | None = None,
    ) -> AuditRecord:
        return await uow.audit.append(
            AuditEvent(
                id=self._ids.new(IdPrefix.EVENT),
                ts=self._clock.now(),
                event=event,
                actor=actor,
                data=data or {},
                agent_id=agent_id,
                intent_id=intent_id,
                operation_id=operation_id,
                request_id=request_id,
            )
        )

    async def agent_request(
        self,
        uow: UnitOfWork,
        ctx: AgentContext,
        endpoint: str,
        outcome: str,
        *,
        data: JsonObject | None = None,
        intent_id: str | None = None,
    ) -> AuditRecord:
        """Пишется на каждый вызов агента, и отклонённый тоже; отказы по частоте — сводкой."""
        return await self.write(
            uow,
            AuditEventType.AGENT_REQUEST,
            actor=ctx.actor,
            data={"endpoint": endpoint, "outcome": outcome, **(data or {})},
            agent_id=ctx.agent_id,
            intent_id=intent_id,
            request_id=ctx.request_id,
        )
