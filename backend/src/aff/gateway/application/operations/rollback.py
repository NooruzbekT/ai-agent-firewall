from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.dto import AgentContext, RollbackResult
from aff.gateway.application.notify import alert_once
from aff.gateway.application.operations.outcome import Events
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.retry import persist_outcome
from aff.gateway.application.taint import SessionTaint
from aff.gateway.domain.connectors import (
    CONNECTOR_UNAVAILABLE,
    STATE_CHANGED,
    ActionSpec,
    CompensationResult,
    ExecutionOutcome,
    ExecutionResult,
)
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.errors import (
    ConnectorUnavailableError,
    DomainError,
    IntentDeniedError,
    IrreversibleError,
    OperationNotFoundError,
    RecordDamagedError,
    StateChangedError,
    UnknownActionError,
    UpstreamError,
)
from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.ports.connector import ConnectorPort, ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.decision_combiner import RULE_HUMAN_APPROVED, RULE_TAINT_PREFIX
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.shared.jsontypes import JsonObject

ENDPOINT = "rollback"
ALERT_KEY = "alert:rollback:"
MAX_CHANGED = 50


@dataclass(frozen=True, slots=True)
class _Caller:
    actor: str
    agent: AgentContext | None = None
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class _Started:
    operation: Operation
    agent_id: str
    connector: ConnectorPort
    spec: ActionSpec


def compensation_view(result: CompensationResult) -> JsonObject:
    return {
        "succeeded": result.succeeded,
        "before": result.before,
        "after": result.after,
        "error": result.error,
    }


class RollbackOperation:
    """Транзакция -> compensate вне транзакции -> транзакция; сбой -> уведомление."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        policies: PolicyHolder,
        taint: SessionTaint,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._audit = audit
        self._notifier = notifier
        self._policies = policies
        self._taint = taint
        self._clock = clock

    async def for_agent(self, ctx: AgentContext, operation_id: str) -> RollbackResult:
        caller = _Caller(actor=ctx.actor, agent=ctx, request_id=ctx.request_id)
        started = await self._start(operation_id, caller)
        return RollbackResult(await self._finish(started, caller), started.spec.agent_fields)

    async def for_admin(
        self, operation_id: str, *, by: str, request_id: str | None = None
    ) -> Operation:
        return await self._run(operation_id, _Caller(actor=by, request_id=request_id))

    async def _run(self, operation_id: str, caller: _Caller) -> Operation:
        return await self._finish(await self._start(operation_id, caller), caller)

    async def _finish(self, started: _Started, caller: _Caller) -> Operation:
        operation_id = started.operation.id
        result = await self._compensate(started)
        operation = await persist_outcome(
            lambda: self._record(started, caller, result),
            "rollback_outcome",
            operation_id=operation_id,
            succeeded=result.succeeded,
        )
        if operation.status is OperationStatus.ROLLBACK_FAILED and not result.succeeded:
            await self._fail(operation, result)
        return operation

    async def _start(self, operation_id: str, caller: _Caller) -> _Started:
        async with self._uow() as uow:
            try:
                started = await self._check(uow, operation_id, caller)
            except DomainError as exc:
                if caller.agent is not None:
                    owned = await self._owned(uow, operation_id, caller.agent)
                    await self._audit.agent_request(
                        uow,
                        caller.agent,
                        ENDPOINT,
                        str(exc.code),
                        data={**_request_data(operation_id, owned), **_refused_by(exc)},
                        intent_id=owned.intent_id if owned else None,
                    )
                    await uow.commit()
                raise
            operation = started.operation
            if caller.agent is not None:
                await self._audit.agent_request(
                    uow,
                    caller.agent,
                    ENDPOINT,
                    "accepted",
                    data=_request_data(operation.id, operation),
                    intent_id=operation.intent_id,
                )
            await self._write(
                uow,
                AuditEventType.ROLLBACK_REQUESTED,
                operation,
                started.agent_id,
                caller,
                {"action": str(operation.action), "by": caller.actor},
                actor=caller.actor,
            )
            await uow.commit()
        return started

    @staticmethod
    async def _owned(uow: UnitOfWork, operation_id: str, agent: AgentContext) -> Operation | None:
        """Чужая операция в журнале агента не раскрывается: как и в ответе, её будто нет."""
        try:
            operation = await uow.operations.get(operation_id)
            intent = await uow.intents.get(operation.intent_id) if operation is not None else None
        except RecordDamagedError:
            return None
        if intent is None or intent.agent_id != agent.agent_id:
            return None
        return operation

    async def _check(self, uow: UnitOfWork, operation_id: str, caller: _Caller) -> _Started:
        operation = await uow.operations.get_for_update(operation_id)
        intent = await uow.intents.get(operation.intent_id) if operation is not None else None
        if operation is None or intent is None:
            raise OperationNotFoundError(details={"operation_id": operation_id})
        if caller.agent is not None and intent.agent_id != caller.agent.agent_id:
            raise OperationNotFoundError(details={"operation_id": operation_id})
        found = self._registry.find_action(operation.action)
        if found is None:
            raise UnknownActionError(details={"action": str(operation.action)})
        connector, spec = found
        if spec.is_irreversible:
            raise IrreversibleError(
                f"{spec.name} cannot be rolled back", {"operation_id": operation.id}
            )
        # Неподходящий статус проверяет start_rollback: его invalid_state приоритетнее запрета.
        if caller.agent is not None and operation.can_transition(OperationStatus.ROLLING_BACK):
            if intent.decided_by is not None:
                raise IntentDeniedError(
                    "A human approved this operation: rollback is available to an operator only",
                    {"operation_id": operation.id, "rules": [RULE_HUMAN_APPROVED]},
                )
            # Запрет, добавленный после исполнения (например, при подозрении на компрометацию),
            # закрывает агенту и откат: оператор откатывает через admin.
            policy = self._policies.current.without_limits()
            decision = evaluate(policy, intent.action, intent.agent_id, intent.params)
            if decision.effect is Effect.DENY:
                raise IntentDeniedError(
                    f"Policy now denies {spec.name}: rollback is available to an operator only",
                    {"operation_id": operation.id, "rules": list(decision.matched_rules)},
                )
            # Откат — тоже изменение состояния: после недоверенного чтения агенту он закрыт.
            tainted = await self._taint.sources(uow, caller.agent)
            if tainted:
                raise IntentDeniedError(
                    "Agent read untrusted data in this session: rollback is available to an "
                    "operator only",
                    {
                        "operation_id": operation.id,
                        "rules": [RULE_TAINT_PREFIX + ",".join(tainted)],
                    },
                )
            # Откат записывает прежнее значение: агент без человека не вернёт то, что политика
            # сейчас пускает только с одобрением (например, лимит выше порога).
            restored = connector.compensation_params(spec, operation.params, _execution(operation))
            if restored != operation.params:
                decision = evaluate(policy, intent.action, intent.agent_id, restored)
                if decision.effect is not Effect.ALLOW:
                    raise IntentDeniedError(
                        f"Policy does not allow the value {spec.name} rollback would restore: "
                        "rollback is available to an operator only",
                        {
                            "operation_id": operation.id,
                            "effect": str(decision.effect),
                            "rules": list(decision.matched_rules),
                        },
                    )
        operation.start_rollback(self._clock.now())
        await uow.operations.save(operation)
        return _Started(operation, intent.agent_id, connector, spec)

    @staticmethod
    async def _compensate(started: _Started) -> CompensationResult:
        operation = started.operation
        try:
            return await started.connector.compensate(
                started.spec, operation.params, _execution(operation)
            )
        except Exception as exc:
            return CompensationResult(
                succeeded=False, error=f"compensate_error:{type(exc).__name__}"
            )

    async def _record(
        self, started: _Started, caller: _Caller, result: CompensationResult
    ) -> Operation:
        async with self._uow() as uow:
            operation = await uow.operations.get_for_update(started.operation.id)
            intent = await uow.intents.get_for_update(started.operation.intent_id)
            if operation is None or intent is None:
                raise RuntimeError("operation disappeared during rollback")
            now = self._clock.now()
            if operation.status is OperationStatus.ROLLBACK_FAILED:
                # Сверка сочла откат прерванным, пока цель отвечала: успех всё равно записывается,
                # а неудача уже записана.
                if not result.succeeded:
                    return operation
                operation.start_rollback(now)
            elif operation.status is not OperationStatus.ROLLING_BACK:
                return operation
            view = compensation_view(result)
            events: Events
            if result.succeeded:
                operation.mark_rolled_back(now, view)
                intent.mark_rolled_back(now)
                await uow.intents.save(intent)
                events = [
                    (
                        AuditEventType.ROLLBACK_COMPLETED,
                        {"changed": changed_paths(result.before, result.after)},
                    )
                ]
            else:
                operation.mark_rollback_failed(now, view)
                events = [(AuditEventType.ROLLBACK_FAILED, {"error": result.error})]
                if result.error == CONNECTOR_UNAVAILABLE:
                    events.append(
                        (
                            AuditEventType.CONNECTOR_UNAVAILABLE,
                            {"connector": operation.action.connector, "stage": "rollback"},
                        )
                    )
            await uow.operations.save(operation)
            for event, data in events:
                await self._write(uow, event, operation, started.agent_id, caller, data)
            await uow.commit()
        return operation

    async def _fail(self, operation: Operation, result: CompensationResult) -> None:
        details: dict[str, object] = {
            "operation_id": operation.id,
            "intent_id": operation.intent_id,
            "action": str(operation.action),
            "error": result.error,
        }
        await alert_once(
            self._uow, self._notifier, ALERT_KEY + operation.id, "Откат не выполнен", details
        )
        error_details = {"intent_id": operation.intent_id, "operation_id": operation.id}
        if result.error == CONNECTOR_UNAVAILABLE:
            raise ConnectorUnavailableError(details=error_details)
        if result.error == STATE_CHANGED:
            raise StateChangedError(details=error_details)
        raise UpstreamError(
            f"Compensation failed: {result.error}", {**error_details, "error": result.error}
        )

    async def _write(
        self,
        uow: UnitOfWork,
        event: AuditEventType,
        operation: Operation,
        agent_id: str,
        caller: _Caller,
        data: JsonObject,
        *,
        actor: str = GATEWAY_ACTOR,
    ) -> None:
        await self._audit.write(
            uow,
            event,
            actor=actor,
            data=data,
            agent_id=agent_id,
            intent_id=operation.intent_id,
            operation_id=operation.id,
            request_id=caller.request_id,
        )


def _execution(operation: Operation) -> ExecutionResult:
    return ExecutionResult(
        ExecutionOutcome.SUCCEEDED,
        external_ref=operation.external_ref,
        data=operation.result,
        compensation_data=operation.compensation_data,
    )


def _request_data(operation_id: str, operation: Operation | None) -> JsonObject:
    if operation is None:
        return {"operation_id": operation_id}
    return {"operation_id": operation_id, "action": str(operation.action)}


def _refused_by(exc: DomainError) -> JsonObject:
    rules = exc.details.get("rules")
    return {"rules": [str(r) for r in rules]} if isinstance(rules, list) else {}


def changed_paths(before: JsonObject, after: JsonObject) -> list[str]:
    """Только пути изменившихся полей: журнал не очистить, а в снимках — данные клиентов
    и балансы; сами снимки остаются в операции."""
    paths: list[str] = []
    for record in sorted(before.keys() | after.keys()):
        old, new = before.get(record), after.get(record)
        if old == new:
            continue
        if isinstance(old, Mapping) and isinstance(new, Mapping):
            fields = sorted(old.keys() | new.keys())
            paths.extend(f"{record}.{f}" for f in fields if old.get(f) != new.get(f))
        else:
            paths.append(record)
    return paths[:MAX_CHANGED]
