from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.dto import AgentContext, ExecuteCommand, ExecuteResult
from aff.gateway.application.notify import notify_safely
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.connectors import ActionSpec, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken, TokenClaims
from aff.gateway.domain.errors import (
    ConnectorUnavailableError,
    DomainError,
    IntentNotFoundError,
    InvalidParamsError,
    ParamsMismatchError,
    PolicyChangedError,
    TokenAlreadyUsedError,
    TokenIntentMismatchError,
    TokenInvalidError,
    TokenMissingError,
    UnknownActionError,
    UpstreamError,
)
from aff.gateway.domain.ports.connector import ConnectorPort, ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.params_validator import ParamsValidator
from aff.gateway.domain.ports.system import Clock, IdGenerator
from aff.gateway.domain.ports.token_signer import TokenSigner
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.shared.ids import IdPrefix
from aff.shared.jsontypes import JsonObject, JsonValue
from aff.shared.logging import get_logger

ENDPOINT = "execute"
UNAVAILABLE = "connector_unavailable"
PARAMS_MISMATCH_REASON = "params_mismatch"
POLICY_CHANGED_REASON = "policy_changed"
FINISH_DELAYS = (0.2, 1.0, 3.0)

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Authorized:
    intent: Intent
    operation: Operation
    connector: ConnectorPort
    spec: ActionSpec


class ExecuteIntent:
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        validator: ParamsValidator,
        policies: PolicyHolder,
        signer: TokenSigner,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        ids: IdGenerator,
    ) -> None:
        self._uow = uow
        self._notifier = notifier
        self._registry = registry
        self._policies = policies
        self._validator = validator
        self._signer = signer
        self._audit = audit
        self._clock = clock
        self._ids = ids

    async def __call__(self, ctx: AgentContext, cmd: ExecuteCommand) -> ExecuteResult:
        authorized = await self._authorize(ctx, cmd)
        result = await self._call_connector(authorized)
        operation = await self._finish(ctx, authorized, result)

        if result.outcome is ExecutionOutcome.FAILED:
            details = {"intent_id": operation.intent_id, "operation_id": operation.id}
            if result.error == UNAVAILABLE:
                raise ConnectorUnavailableError(details=details)
            raise UpstreamError(f"Target system rejected the operation: {result.error}", details)
        return ExecuteResult(operation, authorized.spec.agent_fields)

    async def _authorize(self, ctx: AgentContext, cmd: ExecuteCommand) -> _Authorized:
        async with self._uow() as uow:
            try:
                authorized = await self._check(uow, ctx, cmd)
            except DomainError as exc:
                # Коммит, а не откат: отзыв токена по params_mismatch и события отказа должны
                # сохраниться.
                await self._record_rejection(uow, ctx, cmd, exc)
                await uow.commit()
                if isinstance(exc, ParamsMismatchError | PolicyChangedError):
                    await self._notify_invalidated(cmd.intent_id)
                raise
            intent, operation = authorized.intent, authorized.operation
            await self._audit.agent_request(
                uow, ctx, ENDPOINT, "accepted", data={"action": cmd.action}, intent_id=intent.id
            )
            await self._audit.write(
                uow,
                AuditEventType.OPERATION_STARTED,
                actor=GATEWAY_ACTOR,
                data={"action": str(intent.action), "params_hash": str(intent.params_hash)},
                agent_id=ctx.agent_id,
                intent_id=intent.id,
                operation_id=operation.id,
                request_id=ctx.request_id,
            )
            await uow.commit()
        return authorized

    async def _notify_invalidated(self, intent_id: str) -> None:
        """Карточку одобренной человеком заявки иначе так и оставило бы «Одобрено»."""
        async with self._uow(read_only=True) as uow:
            intent = await uow.intents.get(intent_id)
        if intent is not None and intent.status is IntentStatus.INVALIDATED and intent.decided_by:
            await notify_safely(
                self._notifier.notify_decided(intent), "decided", intent_id=intent.id
            )

    async def _check(self, uow: UnitOfWork, ctx: AgentContext, cmd: ExecuteCommand) -> _Authorized:
        if not cmd.token:
            await self._explain_tokenless(uow, ctx, cmd.intent_id)
            raise TokenMissingError(details={"intent_id": cmd.intent_id})
        try:
            claims = self._signer.verify(cmd.token)
        except TokenInvalidError:
            await self._explain_tokenless(uow, ctx, cmd.intent_id)
            raise
        now = self._clock.now()

        token = await uow.tokens.get(claims.jti)
        if token is None or not self._same_token(token, claims):
            raise TokenInvalidError(details={"reason": "unknown_token"})
        intent = await uow.intents.get_for_update(token.intent_id)
        if intent is None or intent.agent_id != ctx.agent_id:
            raise IntentNotFoundError(details={"intent_id": cmd.intent_id})
        token.assert_usable(now)
        if claims.intent_id != cmd.intent_id or claims.action != cmd.action.strip():
            raise TokenIntentMismatchError(details={"intent_id": cmd.intent_id})

        found = self._registry.find_action(intent.action)
        if found is None:
            raise UnknownActionError(details={"action": str(intent.action)})
        connector, spec = found

        if not self._params_match(spec, cmd, token):
            token.revoke(PARAMS_MISMATCH_REASON)
            await uow.tokens.save(token)
            if intent.can_transition(IntentStatus.INVALIDATED):
                intent.invalidate(now)
                await uow.intents.save(intent)
            raise ParamsMismatchError(details={"intent_id": intent.id})

        # После проверок токена: token_revoked / token_expired приоритетнее invalid_state.
        intent.assert_executable()
        # Политику могли ужесточить после выдачи токена.
        blocking = blocking_decision(
            self._policies.current, intent, human_approved=intent.decided_by is not None
        )
        if blocking is not None:
            token.revoke(POLICY_CHANGED_REASON)
            await uow.tokens.save(token)
            intent.invalidate(now)
            await uow.intents.save(intent)
            raise PolicyChangedError(
                details={
                    "intent_id": intent.id,
                    "effect": str(blocking.effect),
                    "matched_rules": list(blocking.matched_rules),
                }
            )
        if not await uow.tokens.consume(token.jti, now):
            raise TokenAlreadyUsedError(details={"jti": token.jti, "intent_id": intent.id})
        intent.start_execution(now)
        await uow.intents.save(intent)
        operation = Operation.start(
            id=self._ids.new(IdPrefix.OPERATION),
            intent_id=intent.id,
            action=intent.action,
            params=intent.params,
            now=now,
        )
        await uow.operations.add(operation)
        return _Authorized(intent, operation, connector, spec)

    @staticmethod
    async def _explain_tokenless(uow: UnitOfWork, ctx: AgentContext, intent_id: str) -> None:
        """У отклонённых и ожидающих заявок токена нет: в ответе — настоящая причина."""
        intent = await uow.intents.get(intent_id)
        if intent is None or intent.agent_id != ctx.agent_id:
            return
        if intent.status in (IntentStatus.DENIED, IntentStatus.PENDING_APPROVAL):
            intent.assert_executable()

    @staticmethod
    def _same_token(token: IntentToken, claims: TokenClaims) -> bool:
        return token.intent_id == claims.intent_id and token.params_hash.matches(claims.params_hash)

    def _params_match(self, spec: ActionSpec, cmd: ExecuteCommand, token: IntentToken) -> bool:
        """Невалидные params не могут быть одобренными, поэтому считаются несовпадением."""
        try:
            params = self._validator.validate(spec, cmd.params)
        except InvalidParamsError:
            return False
        return ParamsFingerprint.of(spec.name, params).matches(token.params_hash)

    async def _record_rejection(
        self, uow: UnitOfWork, ctx: AgentContext, cmd: ExecuteCommand, exc: DomainError
    ) -> None:
        # Отсутствующий, поддельный или неизвестный токен ничего не говорит об `intent_id` из пути.
        intent_id = (
            None if isinstance(exc, TokenMissingError | TokenInvalidError) else cmd.intent_id
        )
        await self._audit.agent_request(
            uow, ctx, ENDPOINT, str(exc.code), data={"action": cmd.action}, intent_id=intent_id
        )
        details: dict[str, JsonValue] = {"reason": str(exc.code), "intent_id": cmd.intent_id}
        if isinstance(exc, TokenAlreadyUsedError):
            events = [AuditEventType.TOKEN_REUSE_ATTEMPT]
        elif isinstance(exc, ParamsMismatchError):
            events = [AuditEventType.PARAMS_MISMATCH, AuditEventType.TOKEN_REVOKED]
        elif isinstance(exc, PolicyChangedError):
            details["effect"] = str(exc.details["effect"])
            rules = exc.details.get("matched_rules")
            details["matched_rules"] = [str(r) for r in rules] if isinstance(rules, list) else []
            events = [AuditEventType.POLICY_CHANGED, AuditEventType.TOKEN_REVOKED]
        else:
            events = [AuditEventType.TOKEN_REJECTED]
        for event in events:
            await self._audit.write(
                uow,
                event,
                actor=GATEWAY_ACTOR,
                data=details,
                agent_id=ctx.agent_id,
                intent_id=intent_id,
                request_id=ctx.request_id,
            )

    @staticmethod
    async def _call_connector(authorized: _Authorized) -> ExecutionResult:
        intent = authorized.intent
        try:
            return await authorized.connector.execute(authorized.spec, intent.params, intent.id)
        except Exception as exc:
            # Запрос мог дойти до цели: считать, что не дошёл, нельзя.
            return ExecutionResult(
                ExecutionOutcome.UNKNOWN, error=f"execute_error:{type(exc).__name__}"
            )

    async def _finish(
        self, ctx: AgentContext, authorized: _Authorized, result: ExecutionResult
    ) -> Operation:
        # Цель уже исполнила запрос: итог нельзя потерять из-за занятой БД. Транзакция
        # откатывается целиком, поэтому повтор безопасен.
        for delay in FINISH_DELAYS:
            try:
                return await self._record_outcome(ctx, authorized, result)
            except Exception:
                _log.warning(
                    "execute_outcome_retry", operation_id=authorized.operation.id, exc_info=True
                )
                await asyncio.sleep(delay)
        try:
            return await self._record_outcome(ctx, authorized, result)
        except Exception:
            _log.exception(
                "execute_outcome_lost",
                operation_id=authorized.operation.id,
                outcome=str(result.outcome),
                external_ref=result.external_ref,
            )
            raise

    async def _record_outcome(
        self, ctx: AgentContext, authorized: _Authorized, result: ExecutionResult
    ) -> Operation:
        async with self._uow() as uow:
            intent = await uow.intents.get_for_update(authorized.intent.id)
            operation = await uow.operations.get_for_update(authorized.operation.id)
            if intent is None or operation is None:
                raise RuntimeError("intent or operation disappeared during execution")
            now = self._clock.now()
            events = self._apply(intent, operation, result, now)
            await uow.intents.save(intent)
            await uow.operations.save(operation)
            for event, data in events:
                await self._audit.write(
                    uow,
                    event,
                    actor=GATEWAY_ACTOR,
                    data=data,
                    agent_id=ctx.agent_id,
                    intent_id=intent.id,
                    operation_id=operation.id,
                    request_id=ctx.request_id,
                )
            await uow.commit()
        return operation

    @staticmethod
    def _apply(
        intent: Intent, operation: Operation, result: ExecutionResult, now: datetime
    ) -> list[tuple[AuditEventType, JsonObject]]:
        match result.outcome:
            case ExecutionOutcome.SUCCEEDED:
                operation.mark_executed(
                    now,
                    external_ref=result.external_ref,
                    result=result.data,
                    compensation_data=result.compensation_data,
                )
                intent.mark_executed(now)
                return [(AuditEventType.OPERATION_EXECUTED, {"external_ref": result.external_ref})]
            case ExecutionOutcome.FAILED:
                operation.mark_failed(now, {"error": result.error, "data": result.data})
                intent.mark_failed(now)
                events: list[tuple[AuditEventType, JsonObject]] = [
                    (AuditEventType.OPERATION_FAILED, {"error": result.error})
                ]
                if result.error == UNAVAILABLE:
                    events.append(
                        (
                            AuditEventType.CONNECTOR_UNAVAILABLE,
                            {"connector": intent.action.connector, "stage": "execute"},
                        )
                    )
                return events
            case ExecutionOutcome.UNKNOWN:
                operation.mark_unknown(now)
                intent.mark_unknown(now)
                return [(AuditEventType.OPERATION_UNKNOWN, {"error": result.error})]
