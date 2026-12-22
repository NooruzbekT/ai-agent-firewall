from __future__ import annotations

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.notify import notify_safely
from aff.gateway.application.operations.reconcile import STOPPED_KEY
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import IntentNotFoundError, InvalidStateError
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, TokenStatus
from aff.shared.jsontypes import JsonObject

REVOKED_BY_ADMIN = "revoked_by_admin"


class RevokeIntent:
    """`approved`: отзыв непогашенного токена. `executing` и `unknown`: остановка
    автоматических повторов (статус не меняется, ручная сверка доступна)."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._notifier = notifier
        self._clock = clock

    async def __call__(
        self, intent_id: str, *, by: str, request_id: str | None = None
    ) -> IntentResult:
        async with self._uow() as uow:
            intent = await uow.intents.get_for_update(intent_id)
            if intent is None:
                raise IntentNotFoundError(details={"intent_id": intent_id})
            # Иначе карточка одобренной человеком заявки в Telegram осталась бы «Одобрено».
            update_card = intent.status is IntentStatus.APPROVED and intent.decided_by is not None
            if intent.status is IntentStatus.APPROVED:
                await self._revoke_token(uow, intent, by, request_id)
            elif intent.status in (IntentStatus.EXECUTING, IntentStatus.UNKNOWN):
                await self._stop_replays(uow, intent, by, request_id)
            else:
                raise _not_revocable(intent)
            await uow.commit()
        if update_card:
            await notify_safely(
                self._notifier.notify_decided(intent), "decided", intent_id=intent.id
            )
        return IntentResult(intent)

    async def _revoke_token(
        self, uow: UnitOfWork, intent: Intent, by: str, request_id: str | None
    ) -> None:
        token = await uow.tokens.get_by_intent(intent.id)
        if token is None or token.status is not TokenStatus.ISSUED:
            raise _not_revocable(intent)
        token.revoke(REVOKED_BY_ADMIN)
        await uow.tokens.save(token)
        intent.invalidate(self._clock.now())
        await uow.intents.save(intent)
        data: JsonObject = {"reason": REVOKED_BY_ADMIN, "by": by, "jti": token.jti}
        await self._write(uow, AuditEventType.TOKEN_REVOKED, intent, by, data, request_id)

    async def _stop_replays(
        self, uow: UnitOfWork, intent: Intent, by: str, request_id: str | None
    ) -> None:
        operation = await uow.operations.get_by_intent(intent.id)
        if operation is None:
            raise _not_revocable(intent)
        key = STOPPED_KEY + operation.id
        if await uow.kv.get(key) is None:
            await uow.kv.set(key, self._clock.now().isoformat())
        data: JsonObject = {"reason": "reconcile_stopped", "by": by}
        await self._write(
            uow, AuditEventType.OPERATION_UNKNOWN, intent, by, data, request_id, operation.id
        )

    async def _write(
        self,
        uow: UnitOfWork,
        event: AuditEventType,
        intent: Intent,
        by: str,
        data: JsonObject,
        request_id: str | None,
        operation_id: str | None = None,
    ) -> None:
        await self._audit.write(
            uow,
            event,
            actor=by,
            data=data,
            agent_id=intent.agent_id,
            intent_id=intent.id,
            operation_id=operation_id,
            request_id=request_id,
        )


def _not_revocable(intent: Intent) -> InvalidStateError:
    return InvalidStateError(
        f"Intent is {intent.status} without a live token or pending replays",
        {"intent_id": intent.id, "status": str(intent.status)},
    )
