from __future__ import annotations

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.notify import notify_safely
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.tokens import TokenService, token_event_data
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import IntentNotFoundError, InvalidStateError, PolicyChangedError
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.shared.jsontypes import JsonObject


class _Decide:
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

    async def _load_pending(
        self, uow: UnitOfWork, intent_id: str, by: str, request_id: str | None
    ) -> Intent:
        """Просроченная заявка здесь истекает, а не решается, даже если очистка её не тронула."""
        intent = await uow.intents.get_for_update(intent_id)
        if intent is None:
            raise IntentNotFoundError(details={"intent_id": intent_id})
        now = self._clock.now()
        overdue = intent.expires_at is not None and now >= intent.expires_at
        if intent.status is IntentStatus.PENDING_APPROVAL and overdue:
            intent.expire(now)
            await uow.intents.save(intent)
            await self._write(
                uow, intent, AuditEventType.APPROVAL_EXPIRED, GATEWAY_ACTOR, {}, request_id
            )
            await uow.commit()
            # Очистка эту заявку уже не увидит, поэтому кнопки Telegram убираются здесь.
            await notify_safely(
                self._notifier.notify_decided(intent), "decided", intent_id=intent.id
            )
            raise InvalidStateError(
                "Approval window has expired",
                {"intent_id": intent.id, "status": str(intent.status), "by": by},
            )
        return intent

    async def _write(
        self,
        uow: UnitOfWork,
        intent: Intent,
        event: AuditEventType,
        actor: str,
        data: JsonObject,
        request_id: str | None,
    ) -> None:
        await self._audit.write(
            uow,
            event,
            actor=actor,
            data=data,
            agent_id=intent.agent_id,
            intent_id=intent.id,
            request_id=request_id,
        )


class ApproveIntent(_Decide):
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        tokens: TokenService,
        policies: PolicyHolder,
    ) -> None:
        super().__init__(uow=uow, audit=audit, notifier=notifier, clock=clock)
        self._tokens = tokens
        self._policies = policies

    async def __call__(
        self, intent_id: str, *, by: str, request_id: str | None = None
    ) -> IntentResult:
        async with self._uow() as uow:
            intent = await self._load_pending(uow, intent_id, by, request_id)
            now = self._clock.now()
            # До перепроверки: уже решённую заявку перепроверка закрыла бы, не отозвав токен.
            intent.ensure_can_move(IntentStatus.APPROVED)
            # Заявку ставили по прежней политике: человек не может одобрить то, что теперь
            # запрещено.
            blocking = blocking_decision(self._policies.current, intent, human_approved=True)
            if blocking is not None:
                details: JsonObject = {
                    "intent_id": intent.id,
                    "effect": str(blocking.effect),
                    "matched_rules": list(blocking.matched_rules),
                }
                intent.invalidate(now)
                await uow.intents.save(intent)
                await self._write(
                    uow,
                    intent,
                    AuditEventType.POLICY_CHANGED,
                    GATEWAY_ACTOR,
                    {**details, "by": by},
                    request_id,
                )
                await uow.commit()
                await notify_safely(
                    self._notifier.notify_decided(intent), "decided", intent_id=intent.id
                )
                raise PolicyChangedError(details=details)
            intent.approve(by, now)
            token = self._tokens.new_token(intent, now)
            await uow.intents.save(intent)
            await uow.tokens.add(token)
            await self._write(
                uow, intent, AuditEventType.APPROVAL_GRANTED, by, {"by": by}, request_id
            )
            await self._write(
                uow,
                intent,
                AuditEventType.TOKEN_ISSUED,
                GATEWAY_ACTOR,
                token_event_data(token),
                request_id,
            )
            await uow.commit()
        await notify_safely(self._notifier.notify_decided(intent), "decided", intent_id=intent.id)
        return IntentResult(intent)


class RejectIntent(_Decide):
    async def __call__(
        self, intent_id: str, *, by: str, request_id: str | None = None
    ) -> IntentResult:
        async with self._uow() as uow:
            intent = await self._load_pending(uow, intent_id, by, request_id)
            intent.reject(by, self._clock.now())
            await uow.intents.save(intent)
            await self._write(
                uow, intent, AuditEventType.APPROVAL_REJECTED, by, {"by": by}, request_id
            )
            await uow.commit()
        await notify_safely(self._notifier.notify_decided(intent), "decided", intent_id=intent.id)
        return IntentResult(intent)
