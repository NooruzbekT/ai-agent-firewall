from __future__ import annotations

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.isolation import Isolation
from aff.gateway.application.notify import notify_safely
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.repositories import IntentFilter
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, TokenStatus
from aff.shared.jsontypes import JsonObject, JsonValue

BATCH = 100


class ExpireStaleIntents:
    """Фоновая очистка просроченных ожиданий и неиспользованных одобрений."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        batch: int = BATCH,
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._notifier = notifier
        self._clock = clock
        self._batch = batch
        self._isolation = Isolation(clock, "expire_intents")

    async def __call__(self) -> int:
        """Один батч за вызов; остальное — следующими вызовами планировщика."""
        now = self._clock.now()
        flt = IntentFilter(
            statuses=(IntentStatus.PENDING_APPROVAL, IntentStatus.APPROVED), expired_by=now
        )
        async with self._uow() as uow:
            candidates = [i.id for i in (await uow.intents.list(flt, limit=self._batch)).items]
        expired = 0
        for intent_id in candidates:
            intent = await self._isolation.run(intent_id, self._expire)
            if intent is not None:
                expired += 1
                await notify_safely(
                    self._notifier.notify_decided(intent), "expired", intent_id=intent.id
                )
        return expired

    async def _expire(self, intent_id: str) -> Intent | None:
        async with self._uow() as uow:
            intent = await uow.intents.get_for_update(intent_id)
            now = self._clock.now()
            # Перепроверка под блокировкой записи: approve или execute могли успеть раньше.
            if intent is None or intent.expires_at is None or now < intent.expires_at:
                return None
            if intent.status is IntentStatus.PENDING_APPROVAL:
                intent.expire(now)
                await uow.intents.save(intent)
                await self._write(uow, intent, AuditEventType.APPROVAL_EXPIRED, {})
            elif intent.status is IntentStatus.APPROVED:
                intent.expire(now)
                await uow.intents.save(intent)
                data: dict[str, JsonValue] = {"reason": "token_expired"}
                token = await uow.tokens.get_by_intent(intent.id)
                if token is not None and token.status is TokenStatus.ISSUED:
                    token.expire()
                    await uow.tokens.save(token)
                    data["jti"] = token.jti
                await self._write(uow, intent, AuditEventType.INTENT_EXPIRED, data)
            else:
                return None
            await uow.commit()
        return intent

    async def _write(
        self, uow: UnitOfWork, intent: Intent, event: AuditEventType, data: JsonObject
    ) -> None:
        await self._audit.write(
            uow,
            event,
            actor=GATEWAY_ACTOR,
            data=data,
            agent_id=intent.agent_id,
            intent_id=intent.id,
        )
