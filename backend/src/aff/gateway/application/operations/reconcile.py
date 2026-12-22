from __future__ import annotations

from datetime import datetime, timedelta

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.notify import alert_once, notify_safely
from aff.gateway.application.operations.outcome import Events, apply_outcome, is_conclusive
from aff.gateway.application.operations.rollback import ALERT_KEY as ROLLBACK_ALERT_KEY
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.connectors import ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.errors import InvalidStateError, OperationNotFoundError
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.repositories import OperationFilter
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.decision import Decision
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.shared.jsontypes import JsonObject

BATCH = 100
# Повторы идут последовательно, каждый до таймаута коннектора: проход должен оставаться коротким.
REPLAY_BATCH = 20
ROLLBACK_INTERRUPTED = "rollback_interrupted"
WINDOW_CLOSED_KEY = "reconcile_window_closed:"
POLICY_BLOCKED_KEY = "reconcile_policy_blocked:"
STOPPED_KEY = "reconcile_stopped:"
REPLAY_AFTER_FAILURE = "replay_succeeded_after_failure"
REPLAY_ALERT_KEY = "alert:replay_after_failure:"

S = OperationStatus


class _Reconciler:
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

    async def _replay(self, operation: Operation, intent: Intent) -> ExecutionResult:
        """Повтор с тем же ключом идемпотентности: цель отдаёт сохранённый ответ первой
        попытки или исполняет запрос, если первая до неё не дошла."""
        found = self._registry.find_action(operation.action)
        if found is None:
            return ExecutionResult(ExecutionOutcome.UNKNOWN, error="unknown_action")
        connector, spec = found
        try:
            return await connector.execute(spec, intent.params, intent.id)
        except Exception as exc:
            return ExecutionResult(
                ExecutionOutcome.UNKNOWN, error=f"execute_error:{type(exc).__name__}"
            )

    async def _resolve(
        self,
        operation_id: str,
        result: ExecutionResult,
        *,
        actor: str,
        request_id: str | None = None,
        note: JsonObject | None = None,
    ) -> tuple[Operation | None, bool]:
        """Каждый отправленный повтор попадает в журнал. Второе значение — сменился ли статус;
        операцию, уже выведенную из `unknown` другим путём, не трогает."""
        after_failure = False
        async with self._uow() as uow:
            operation = await uow.operations.get_for_update(operation_id)
            intent = await uow.intents.get_for_update(operation.intent_id) if operation else None
            if operation is None or intent is None:
                return None, False
            events: Events
            if operation.status is not S.UNKNOWN:
                if (
                    operation.status is not S.FAILED
                    or result.outcome is not ExecutionOutcome.SUCCEEDED
                ):
                    return operation, False
                # Execute записал отказ, а повтор исполнил действие: решает человек.
                after_failure = True
                events = [
                    (
                        AuditEventType.OPERATION_UNKNOWN,
                        {"reason": REPLAY_AFTER_FAILURE, "external_ref": result.external_ref},
                    )
                ]
            elif is_conclusive(result):
                events = apply_outcome(intent, operation, result, self._clock.now())
                await uow.intents.save(intent)
                await uow.operations.save(operation)
                events = [(event, {**data, "reconciled": True}) for event, data in events]
            else:
                events = [
                    (
                        AuditEventType.OPERATION_UNKNOWN,
                        {"reason": "reconcile_inconclusive", "error": result.error},
                    )
                ]
            for event, data in events:
                await _write(
                    self._audit,
                    uow,
                    event,
                    operation,
                    intent.agent_id,
                    {**data, **(note or {})},
                    actor=actor,
                    request_id=request_id,
                )
            await uow.commit()
        if after_failure:
            await alert_once(
                self._uow,
                self._notifier,
                REPLAY_ALERT_KEY + operation.id,
                "Повтор исполнил операцию, записанную как отказ: нужна ручная проверка",
                _details(operation, REPLAY_AFTER_FAILURE),
            )
            return operation, False
        return operation, operation.status is not S.UNKNOWN

    async def _load(self, operation_id: str) -> tuple[Operation, Intent] | None:
        async with self._uow(read_only=True) as uow:
            operation = await uow.operations.get(operation_id)
            intent = await uow.intents.get(operation.intent_id) if operation else None
        if operation is None or intent is None:
            return None
        return operation, intent


class ReconcileOperations(_Reconciler):
    """Фоновая сверка: зависшие `executing` -> `unknown`, повтор `unknown` в пределах окна,
    прерванные откаты -> `rollback_failed`."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        policies: PolicyHolder,
        clock: Clock,
        stuck_after: timedelta,
        max_age: timedelta,
        batch: int = BATCH,
        replay_batch: int = REPLAY_BATCH,
    ) -> None:
        super().__init__(uow=uow, registry=registry, audit=audit, notifier=notifier, clock=clock)
        self._policies = policies
        self._stuck_after = stuck_after
        self._max_age = max_age
        self._batch = batch
        self._replay_batch = replay_batch

    async def __call__(self) -> int:
        """Сколько операций сменили статус; по батчу на каждый шаг за вызов."""
        changed = await self._mark_stuck_executing()
        changed += await self._fail_stuck_rollbacks()
        changed += await self._replay_unknown()
        await self._close_window()
        return changed

    async def _candidates(self, flt: OperationFilter, limit: int | None = None) -> list[str]:
        async with self._uow(read_only=True) as uow:
            page = await uow.operations.list(flt, limit=limit or self._batch)
        return [o.id for o in page.items]

    async def _mark_stuck_executing(self) -> int:
        """Процесс упал или потерял итог между вызовом цели и записью исхода."""
        threshold = self._clock.now() - self._stuck_after
        changed = 0
        for operation_id in await self._candidates(
            OperationFilter(statuses=(S.EXECUTING,), updated_before=threshold, oldest_first=True)
        ):
            async with self._uow() as uow:
                operation = await uow.operations.get_for_update(operation_id)
                intent = (
                    await uow.intents.get_for_update(operation.intent_id) if operation else None
                )
                if operation is None or intent is None:
                    continue
                if not _still(operation, S.EXECUTING, threshold):
                    continue
                now = self._clock.now()
                operation.mark_unknown(now)
                intent.mark_unknown(now)
                await uow.operations.save(operation)
                await uow.intents.save(intent)
                await _write(
                    self._audit,
                    uow,
                    AuditEventType.OPERATION_UNKNOWN,
                    operation,
                    intent.agent_id,
                    {"reason": "stuck_executing"},
                )
                await uow.commit()
            changed += 1
        return changed

    async def _fail_stuck_rollbacks(self) -> int:
        """Повтор отката безопасен: компенсация идёт с ключом `<intent_id>:compensate`."""
        threshold = self._clock.now() - self._stuck_after
        failed: list[Operation] = []
        for operation_id in await self._candidates(
            OperationFilter(statuses=(S.ROLLING_BACK,), updated_before=threshold, oldest_first=True)
        ):
            async with self._uow() as uow:
                operation = await uow.operations.get_for_update(operation_id)
                intent = await uow.intents.get(operation.intent_id) if operation else None
                if operation is None or intent is None:
                    continue
                if not _still(operation, S.ROLLING_BACK, threshold):
                    continue
                operation.mark_rollback_failed(
                    self._clock.now(),
                    {"succeeded": False, "before": {}, "after": {}, "error": ROLLBACK_INTERRUPTED},
                )
                await uow.operations.save(operation)
                await _write(
                    self._audit,
                    uow,
                    AuditEventType.ROLLBACK_FAILED,
                    operation,
                    intent.agent_id,
                    {"error": ROLLBACK_INTERRUPTED},
                )
                await uow.commit()
            failed.append(operation)
        for operation in failed:
            await alert_once(
                self._uow,
                self._notifier,
                ROLLBACK_ALERT_KEY + operation.id,
                "Откат прерван, нужен повтор",
                _details(operation, ROLLBACK_INTERRUPTED),
            )
        return len(failed)

    async def _replay_unknown(self) -> int:
        """От старых к новым: иначе при долгом простое цели старые операции не дождутся
        ни одной попытки до закрытия окна. Лимит — на отправленные повторы: остановленные
        и заблокированные политикой не должны занимать места новых."""
        flt = OperationFilter(
            statuses=(S.UNKNOWN,),
            updated_after=self._clock.now() - self._max_age,
            oldest_first=True,
        )
        changed = sent = 0
        cursor: str | None = None
        while sent < self._replay_batch:
            async with self._uow(read_only=True) as uow:
                page = await uow.operations.list(flt, cursor=cursor, limit=self._batch)
            for candidate in page.items:
                if sent >= self._replay_batch:
                    break
                loaded = await self._load(candidate.id)
                if loaded is None or loaded[0].status is not S.UNKNOWN:
                    continue
                operation, intent = loaded
                found = self._registry.find_action(operation.action)
                if found is None or await self._stopped(operation.id):
                    continue
                if self._clock.now() - _approved_at(intent) >= self._max_age:
                    # Зависшая executing после долгого простоя: unknown свежий, одобрение — нет.
                    await self._close(operation, intent)
                    continue
                # Если первая попытка до цели не дошла, повтор исполнил бы действие, которое
                # политика сейчас не пускает.
                blocking = blocking_decision(
                    self._policies.current, intent, human_approved=intent.decided_by is not None
                )
                if blocking is not None:
                    await self._block(operation, intent, blocking)
                    continue
                result = await self._replay(operation, intent)
                sent += 1
                _, transitioned = await self._resolve(operation.id, result, actor=GATEWAY_ACTOR)
                changed += transitioned
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return changed

    async def _block(self, operation: Operation, intent: Intent, decision: Decision) -> None:
        data: JsonObject = {
            "reason": "reconcile_replay",
            "effect": str(decision.effect),
            "matched_rules": list(decision.matched_rules),
        }
        if await self._mark_once(
            POLICY_BLOCKED_KEY, operation, intent.agent_id, data, AuditEventType.POLICY_CHANGED
        ):
            await self._alert(
                "Повтор операции остановлен: политика стала строже", operation, "policy_blocked"
            )

    async def _close_window(self) -> None:
        """Поздний повтор исполнил бы действие далеко от момента одобрения: дальше решает
        человек (`POST /admin/operations/{id}/reconcile`). Остановленные отзывом тоже: исход
        всё равно не подтверждён, а отзыв мог прийти ещё в `executing`."""
        for operation_id in await self._candidates(
            OperationFilter(statuses=(S.UNKNOWN,), updated_before=self._clock.now() - self._max_age)
        ):
            loaded = await self._load(operation_id)
            if loaded is not None:
                await self._close(*loaded)

    async def _close(self, operation: Operation, intent: Intent) -> None:
        data: JsonObject = {"reason": "reconcile_window_closed"}
        if await self._mark_once(WINDOW_CLOSED_KEY, operation, intent.agent_id, data):
            await self._alert(
                "Исход операции не подтверждён, автоматическая сверка остановлена",
                operation,
                "reconcile_window_closed",
            )

    async def _stopped(self, operation_id: str) -> bool:
        async with self._uow(read_only=True) as uow:
            return await uow.kv.get(STOPPED_KEY + operation_id) is not None

    async def _mark_once(
        self,
        prefix: str,
        operation: Operation,
        agent_id: str,
        data: JsonObject,
        event: AuditEventType = AuditEventType.OPERATION_UNKNOWN,
    ) -> bool:
        """Отметка и событие журнала — в одной транзакции; False, если отметка уже есть
        или операция успела выйти из `unknown`."""
        async with self._uow() as uow:
            current = await uow.operations.get(operation.id)
            key = prefix + operation.id
            if current is None or current.status is not S.UNKNOWN:
                return False
            if await uow.kv.get(key) is not None:
                return False
            await uow.kv.set(key, self._clock.now().isoformat())
            await _write(self._audit, uow, event, operation, agent_id, data)
            await uow.commit()
        return True

    async def _alert(self, message: str, operation: Operation, reason: str) -> None:
        await notify_safely(
            self._notifier.notify_alert(message, _details(operation, reason)),
            reason,
            operation_id=operation.id,
        )


class ReconcileOperation(_Reconciler):
    """Ручная сверка одной `unknown`-операции оператором: явное решение человека, поэтому
    ни окно, ни остановка, ни перепроверка политики её не ограничивают."""

    async def __call__(
        self, operation_id: str, *, by: str, request_id: str | None = None
    ) -> Operation:
        loaded = await self._load(operation_id)
        if loaded is None:
            raise OperationNotFoundError(details={"operation_id": operation_id})
        operation, intent = loaded
        if operation.status is not S.UNKNOWN:
            raise InvalidStateError(
                f"Operation is {operation.status}, only unknown can be reconciled",
                {"operation_id": operation.id, "status": str(operation.status)},
            )
        result = await self._replay(operation, intent)
        resolved, _ = await self._resolve(
            operation_id, result, actor=by, request_id=request_id, note={"by": by}
        )
        if resolved is None:
            raise OperationNotFoundError(details={"operation_id": operation_id})
        return resolved


def _approved_at(intent: Intent) -> datetime:
    """Решение человека или автоодобрение при preview."""
    return intent.decided_at or intent.created_at


def _still(operation: Operation, status: OperationStatus, threshold: datetime) -> bool:
    """Перепроверка под блокировкой: операцию мог успеть сдвинуть execute или откат."""
    return operation.status is status and operation.updated_at < threshold


def _details(operation: Operation, reason: str) -> dict[str, object]:
    return {
        "operation_id": operation.id,
        "intent_id": operation.intent_id,
        "action": str(operation.action),
        "reason": reason,
    }


async def _write(
    audit: AuditWriter,
    uow: UnitOfWork,
    event: AuditEventType,
    operation: Operation,
    agent_id: str | None,
    data: JsonObject,
    *,
    actor: str = GATEWAY_ACTOR,
    request_id: str | None = None,
) -> None:
    await audit.write(
        uow,
        event,
        actor=actor,
        data=data,
        agent_id=agent_id,
        intent_id=operation.intent_id,
        operation_id=operation.id,
        request_id=request_id,
    )
