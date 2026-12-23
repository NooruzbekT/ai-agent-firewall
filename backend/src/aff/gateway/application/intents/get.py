from __future__ import annotations

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import AgentContext, IntentResult
from aff.gateway.application.tokens import TokenService
from aff.gateway.domain.errors import IntentNotFoundError
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, TokenStatus

ENDPOINT = "get_intent"


class GetIntent:
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        tokens: TokenService,
        audit: AuditWriter,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def __call__(self, ctx: AgentContext, intent_id: str) -> IntentResult:
        async with self._uow() as uow:
            intent = await uow.intents.get(intent_id)
            if intent is None or not intent.belongs_to(ctx.agent_id, ctx.session):
                await self._audit.agent_request(
                    uow, ctx, ENDPOINT, "intent_not_found", data={"intent_id": intent_id}
                )
                await uow.commit()
                raise IntentNotFoundError(details={"intent_id": intent_id})
            token = (
                await uow.tokens.get_by_intent(intent.id)
                if intent.status is IntentStatus.APPROVED
                else None
            )
            await self._audit.agent_request(uow, ctx, ENDPOINT, "ok", intent_id=intent.id)
            await uow.commit()

        found = self._registry.find_action(intent.action)
        # Действие пропало из реестра — агент не видит ничего.
        agent_fields = found[1].agent_fields if found is not None else frozenset[str]()
        if (
            token is None
            or token.status is not TokenStatus.ISSUED
            or token.is_expired_at(self._clock.now())
        ):
            return IntentResult(intent, agent_fields=agent_fields)
        return IntentResult(intent, self._tokens.present(token, intent), agent_fields)
