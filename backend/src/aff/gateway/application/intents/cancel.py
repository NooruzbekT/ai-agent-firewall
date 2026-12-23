from __future__ import annotations

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import AgentContext, IntentResult
from aff.gateway.application.notify import notify_safely
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import DomainError, IntentNotFoundError, InvalidStateError
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, TokenStatus
from aff.shared.jsontypes import JsonValue

ENDPOINT = "cancel"
CANCELLED_BY_AGENT = "cancelled_by_agent"


class CancelIntent:
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._audit = audit
        self._notifier = notifier
        self._clock = clock

    async def __call__(
        self, ctx: AgentContext, intent_id: str, reason: str | None = None
    ) -> IntentResult:
        async with self._uow() as uow:
            try:
                intent, previous = await self._cancel(uow, ctx, intent_id, reason)
            except DomainError as exc:
                await self._audit.agent_request(
                    uow, ctx, ENDPOINT, str(exc.code), data={"intent_id": intent_id}
                )
                await uow.commit()
                raise
            await self._audit.agent_request(uow, ctx, ENDPOINT, "ok", intent_id=intent.id)
            await uow.commit()
        # Карточка есть у заявки, которая ждала человека или была им одобрена.
        if previous is IntentStatus.PENDING_APPROVAL or intent.decided_by is not None:
            await notify_safely(
                self._notifier.notify_decided(intent), "cancelled", intent_id=intent.id
            )
        found = self._registry.find_action(intent.action)
        agent_fields = found[1].agent_fields if found is not None else frozenset[str]()
        return IntentResult(intent, agent_fields=agent_fields)

    async def _cancel(
        self, uow: UnitOfWork, ctx: AgentContext, intent_id: str, reason: str | None
    ) -> tuple[Intent, IntentStatus]:
        intent = await uow.intents.get_for_update(intent_id)
        if intent is None or not intent.belongs_to(ctx.agent_id, ctx.session):
            raise IntentNotFoundError(details={"intent_id": intent_id})
        previous = intent.status
        if previous not in (IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED):
            raise InvalidStateError(
                f"Intent is {previous} and cannot be cancelled",
                {"intent_id": intent.id, "status": str(previous)},
            )
        now = self._clock.now()
        data: dict[str, JsonValue] = {"previous_status": str(previous)}
        token = await uow.tokens.get_by_intent(intent.id)
        if token is not None and token.status is TokenStatus.ISSUED:
            token.revoke(CANCELLED_BY_AGENT)
            await uow.tokens.save(token)
            data["jti"] = token.jti
        intent.cancel(now, reason)
        await uow.intents.save(intent)
        await self._audit.write(
            uow,
            AuditEventType.INTENT_CANCELLED,
            actor=ctx.actor,
            data=data,
            agent_id=intent.agent_id,
            intent_id=intent.id,
            request_id=ctx.request_id,
        )
        return intent, previous
