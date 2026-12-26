from __future__ import annotations

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.intents.simulation import assess, preview_of, simulate
from aff.gateway.application.notify import notify_safely
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.tokens import TokenService, token_event_data
from aff.gateway.domain.connectors import CONNECTOR_UNAVAILABLE, ActionSpec, SimulationResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import (
    ConnectorUnavailableError,
    DomainError,
    IntentNotFoundError,
    InvalidStateError,
    PolicyChangedError,
    PreviewChangedError,
    UnknownActionError,
    UpstreamError,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.preview_changes import changed_paths
from aff.gateway.domain.value_objects.enums import ClosedReason, IntentStatus
from aff.shared.jsontypes import JsonObject

MAX_CHANGED = 50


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
        """Просроченная заявка истекает здесь же, не дожидаясь фоновой очистки."""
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
    """Одобряется то, что человек видел: перед решением симуляция повторяется, и при другом
    результате заявка ждёт нового решения с новым предпросмотром."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        registry: ConnectorRegistry,
        tokens: TokenService,
        policies: PolicyHolder,
    ) -> None:
        super().__init__(uow=uow, audit=audit, notifier=notifier, clock=clock)
        self._registry = registry
        self._tokens = tokens
        self._policies = policies

    async def __call__(
        self,
        intent_id: str,
        *,
        by: str,
        request_id: str | None = None,
        preview_version: str | None = None,
    ) -> IntentResult:
        """`preview_version` — отпечаток предпросмотра на экране решающего."""
        async with self._uow(read_only=True) as uow:
            seen = await uow.intents.get(intent_id)
        if seen is None:
            raise IntentNotFoundError(details={"intent_id": intent_id})
        spec, simulation = await self._simulate(seen)
        refusal: DomainError | None
        async with self._uow() as uow:
            intent = await self._load_pending(uow, intent_id, by, request_id)
            now = self._clock.now()
            # До перепроверки: уже решённую заявку перепроверка закрыла бы, не отозвав токен.
            intent.ensure_can_move(IntentStatus.APPROVED)
            # Заявку ставили по прежней политике: человек не может одобрить то, что теперь
            # запрещено.
            blocking = await self._policies.recheck(uow, intent, now, approving=True)
            if blocking is not None:
                details: JsonObject = {
                    "intent_id": intent.id,
                    "effect": str(blocking.effect),
                    "matched_rules": list(blocking.matched_rules),
                }
                intent.invalidate(now, ClosedReason.POLICY_CHANGED)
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
            shown = preview_version or seen.preview.version
            if not simulation.ok:
                refusal = await self._record_unavailable(uow, intent, simulation, by, request_id)
            else:
                refusal = await self._refresh(uow, intent, shown, spec, simulation, by, request_id)
            if refusal is None:
                await self._grant(uow, intent, by, request_id)
            await uow.commit()
        if refusal is not None:
            if intent.preview.version != seen.preview.version:
                await notify_safely(
                    self._notifier.notify_pending(intent), "pending", intent_id=intent.id
                )
            raise refusal
        await notify_safely(self._notifier.notify_decided(intent), "decided", intent_id=intent.id)
        return IntentResult(intent)

    async def _simulate(self, intent: Intent) -> tuple[ActionSpec, SimulationResult]:
        """Вне транзакции: пока цель отвечает, заявку могут решить, отозвать или закрыть по
        сроку — это проверяется после, под блокировкой записи."""
        found = self._registry.find_action(intent.action)
        if found is None:
            raise UnknownActionError(details={"action": str(intent.action)})
        connector, spec = found
        if intent.status is not IntentStatus.PENDING_APPROVAL:
            return spec, SimulationResult.failed("not_pending")
        return spec, await simulate(connector, spec, intent.params)

    async def _refresh(
        self,
        uow: UnitOfWork,
        intent: Intent,
        shown: str,
        spec: ActionSpec,
        simulation: SimulationResult,
        by: str,
        request_id: str | None,
    ) -> PreviewChangedError | None:
        """None — человек видел актуальный предпросмотр, и операция должна пройти."""
        outdated = shown != intent.preview.version
        fresh = preview_of(spec, simulation)
        changed = changed_paths(intent.preview, fresh)
        if changed:
            risk = await assess(uow, spec, intent.params, simulation)
            intent.refresh_preview(fresh, risk, self._clock.now())
            await uow.intents.save(intent)
            await self._write(
                uow,
                intent,
                AuditEventType.PREVIEW_CHANGED,
                GATEWAY_ACTOR,
                {
                    "by": by,
                    "changed": list(changed[:MAX_CHANGED]),
                    "would_succeed": fresh.would_succeed,
                    "error": fresh.error,
                },
                request_id,
            )
        if not changed and not outdated and fresh.would_succeed:
            return None
        return _preview_changed(intent, changed)

    async def _record_unavailable(
        self,
        uow: UnitOfWork,
        intent: Intent,
        simulation: SimulationResult,
        by: str,
        request_id: str | None,
    ) -> DomainError:
        error = simulation.error
        data: JsonObject = {"error": error, "stage": "approve", "by": by}
        await self._write(
            uow, intent, AuditEventType.SHADOW_FAILED, GATEWAY_ACTOR, data, request_id
        )
        details = {"intent_id": intent.id, "error": error}
        if error != CONNECTOR_UNAVAILABLE:
            return UpstreamError("Preview could not be refreshed; the intent stays open", details)
        await self._write(
            uow,
            intent,
            AuditEventType.CONNECTOR_UNAVAILABLE,
            GATEWAY_ACTOR,
            {"connector": intent.action.connector, "stage": "approve"},
            request_id,
        )
        return ConnectorUnavailableError(
            "Target system is unavailable; the intent stays open", details
        )

    async def _grant(
        self, uow: UnitOfWork, intent: Intent, by: str, request_id: str | None
    ) -> None:
        now = self._clock.now()
        intent.approve(by, now)
        token = self._tokens.new_token(intent, now)
        await uow.intents.save(intent)
        await uow.tokens.add(token)
        await self._write(uow, intent, AuditEventType.APPROVAL_GRANTED, by, {"by": by}, request_id)
        await self._write(
            uow,
            intent,
            AuditEventType.TOKEN_ISSUED,
            GATEWAY_ACTOR,
            token_event_data(token),
            request_id,
        )


def _preview_changed(intent: Intent, changed: tuple[str, ...]) -> PreviewChangedError:
    preview = intent.preview
    details = {
        "intent_id": intent.id,
        "would_succeed": preview.would_succeed,
        "error": preview.error,
        "changed": list(changed[:MAX_CHANGED]),
        "diff": [
            {"path": d.path, "before": d.before, "after": d.after}
            for d in preview.diff[:MAX_CHANGED]
        ],
    }
    if preview.would_succeed:
        return PreviewChangedError(details=details)
    return PreviewChangedError(
        f"The target would now reject the operation: {preview.error or 'unknown error'}", details
    )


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
