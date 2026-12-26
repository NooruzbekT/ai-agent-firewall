from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.isolation import Isolation, retry_pause
from aff.gateway.application.notify import alert_once, notify_safely
from aff.gateway.application.operations.outcome import (
    Events,
    alert_late_success,
    apply_outcome,
    is_conclusive,
    is_late_success,
)
from aff.gateway.application.operations.rollback import ALERT_KEY as ROLLBACK_ALERT_KEY
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.connectors import ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.errors import (
    InvalidStateError,
    OperationNotFoundError,
    ParamsMismatchError,
    RecordDamagedError,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.repositories import OperationFilter
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.journal_state import replay
from aff.gateway.domain.value_objects.decision import Decision
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.shared.jsontypes import JsonObject

BATCH = 100
# Повторы идут последовательно, каждый до таймаута коннектора: проход должен оставаться коротким.
REPLAY_BATCH = 20
ROLLBACK_INTERRUPTED = "rollback_interrupted"
WINDOW_CLOSED = "reconcile_window_closed"
POLICY_BLOCKED = "policy_blocked"
PARAMS_BLOCKED = "params_mismatch"
REPLAY = "reconcile_replay"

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
        """Неподтверждённый повтор тоже пишется в журнал. Второе значение — сменился ли статус;
        исход, уже записанный другим путём, меняет только успех после отказа."""
        async with self._uow() as uow:
            operation = await uow.operations.get_for_update(operation_id)
            intent = await uow.intents.get_for_update(operation.intent_id) if operation else None
            if operation is None or intent is None:
                return None, False
            now = self._clock.now()
            events: Events
            if is_conclusive(result):
                events = apply_outcome(intent, operation, result, now)
                if not events:
                    return operation, False
                await uow.intents.save(intent)
                events = [(event, {**data, "reconciled": True}) for event, data in events]
            elif operation.status is not S.UNKNOWN:
                return operation, False
            else:
                operation.reconcile_later(now + retry_pause(operation.reconcile.attempts))
                events = [
                    (
                        AuditEventType.OPERATION_UNKNOWN,
                        {"reason": "reconcile_inconclusive", "error": result.error},
                    )
                ]
            await uow.operations.save(operation)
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
        # Ручную сверку запустил человек: исход он видит в ответе.
        if note is None and is_late_success(events):
            await alert_late_success(self._uow, self._notifier, operation)
        return operation, operation.status is not S.UNKNOWN

    async def _load(self, operation_id: str) -> tuple[Operation, Intent] | None:
        async with self._uow(read_only=True) as uow:
            operation = await uow.operations.get(operation_id)
            intent = await uow.intents.get(operation.intent_id) if operation else None
        if operation is None or intent is None:
            return None
        return operation, intent

    async def _params_intact(self, intent: Intent) -> bool:
        """Повтор берёт params из базы, а токен уже погашен: разрешённый хеш — в журнале."""
        async with self._uow(read_only=True) as uow:
            journal = replay(await uow.audit.trail([intent.id]))
        actual = ParamsFingerprint.of(intent.action, intent.params)
        return journal is not None and journal.params_hash == actual.value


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
        self._isolation = Isolation(clock, "reconcile_operations")

    async def __call__(self) -> int:
        """Сколько операций сменили статус; каждый шаг ограничен, остаток — следующим вызовам."""
        changed = await self._mark_stuck_executing()
        changed += await self._fail_stuck_rollbacks()
        changed += await self._replay_unknown()
        await self._close_window()
        return changed

    async def _candidates(self, flt: OperationFilter, limit: int | None = None) -> list[str]:
        async with self._uow(read_only=True) as uow:
            page = await uow.operations.list(flt, limit=limit or self._batch)
        return [o.id for o in page.items]

    def _stuck_since(self) -> datetime:
        return self._clock.now() - self._stuck_after

    def _stuck(self, operation: Operation, status: OperationStatus) -> bool:
        """Перепроверка под блокировкой: операцию мог успеть сдвинуть execute или откат."""
        return operation.status is status and operation.updated_at < self._stuck_since()

    async def _mark_stuck_executing(self) -> int:
        """Процесс упал или потерял итог между вызовом цели и записью исхода."""
        changed = 0
        for operation_id in await self._candidates(
            OperationFilter(
                statuses=(S.EXECUTING,), updated_before=self._stuck_since(), oldest_first=True
            )
        ):
            if await self._isolation.run(operation_id, self._mark_stuck):
                changed += 1
        return changed

    async def _mark_stuck(self, operation_id: str) -> bool:
        async with self._uow() as uow:
            operation = await uow.operations.get_for_update(operation_id)
            intent = await uow.intents.get_for_update(operation.intent_id) if operation else None
            if operation is None or intent is None or not self._stuck(operation, S.EXECUTING):
                return False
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
        return True

    async def _fail_stuck_rollbacks(self) -> int:
        """Повтор отката безопасен: компенсация идёт с ключом `<intent_id>:compensate`."""
        failed: list[Operation] = []
        for operation_id in await self._candidates(
            OperationFilter(
                statuses=(S.ROLLING_BACK,), updated_before=self._stuck_since(), oldest_first=True
            )
        ):
            operation = await self._isolation.run(operation_id, self._fail_rollback)
            if operation is not None:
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

    async def _fail_rollback(self, operation_id: str) -> Operation | None:
        async with self._uow() as uow:
            operation = await uow.operations.get_for_update(operation_id)
            intent = await uow.intents.get(operation.intent_id) if operation else None
            if operation is None or intent is None or not self._stuck(operation, S.ROLLING_BACK):
                return None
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
        return operation

    async def _replay_unknown(self) -> int:
        """От старых к новым: иначе при долгом простое цели старые операции не дождутся
        ни одной попытки до закрытия окна. Лимит — на отправленные повторы: заблокированные
        политикой не должны занимать места новых."""
        now = self._clock.now()
        flt = OperationFilter(
            statuses=(S.UNKNOWN,),
            updated_after=now - self._max_age,
            reconcile_due=now,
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
                moved = await self._isolation.run(candidate.id, self._replay_one)
                if moved is not None:
                    sent += 1
                    changed += moved
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        return changed

    async def _replay_one(self, operation_id: str) -> bool | None:
        """Сменился ли статус; None — повтор не отправлен."""
        loaded = await self._load(operation_id)
        if loaded is None or not loaded[0].reconcile_due(self._clock.now()):
            return None
        operation, intent = loaded
        if self._registry.find_action(operation.action) is None:
            return None
        if self._clock.now() - _approved_at(intent) >= self._max_age:
            # Зависшая executing после долгого простоя: unknown свежий, одобрение — нет.
            await self._close(operation, intent)
            return None
        _check_unknown(intent)
        if not await self._params_intact(intent):
            await self._block_params(operation, intent)
            return None
        # Если первая попытка до цели не дошла, повтор исполнил бы действие, которое
        # политика сейчас не пускает.
        async with self._uow(read_only=True) as uow:
            blocking = await self._policies.recheck(uow, intent, self._clock.now())
        if blocking is not None:
            await self._block(operation, intent, blocking)
            return None
        result = await self._replay(operation, intent)
        _, transitioned = await self._resolve(operation.id, result, actor=GATEWAY_ACTOR)
        return transitioned

    async def _block(self, operation: Operation, intent: Intent, decision: Decision) -> None:
        data: JsonObject = {
            "reason": REPLAY,
            "effect": str(decision.effect),
            "matched_rules": list(decision.matched_rules),
        }
        if await self._mark_once(
            Operation.block_reconcile,
            operation,
            intent.agent_id,
            data,
            AuditEventType.POLICY_CHANGED,
        ):
            await self._alert(
                "Повтор операции остановлен: правила стали строже", operation, POLICY_BLOCKED
            )

    async def _block_params(self, operation: Operation, intent: Intent) -> None:
        data: JsonObject = {"reason": REPLAY, "stored": True}
        if await self._mark_once(
            Operation.block_reconcile,
            operation,
            intent.agent_id,
            data,
            AuditEventType.PARAMS_MISMATCH,
        ):
            await self._alert(
                "Повтор операции остановлен: параметры в базе не те, что были разрешены",
                operation,
                PARAMS_BLOCKED,
            )

    async def _close_window(self) -> None:
        """Поздний повтор исполнил бы действие далеко от момента одобрения: дальше решает
        человек (`POST /admin/operations/{id}/reconcile`). Остановленные отзывом тоже: исход
        всё равно не подтверждён, а отзыв мог прийти ещё в `executing`."""
        for operation_id in await self._candidates(
            OperationFilter(
                statuses=(S.UNKNOWN,),
                updated_before=self._clock.now() - self._max_age,
                reconcile_open=True,
                oldest_first=True,
            )
        ):
            await self._isolation.run(operation_id, self._close_one)

    async def _close_one(self, operation_id: str) -> None:
        loaded = await self._load(operation_id)
        if loaded is not None:
            await self._close(*loaded)

    async def _close(self, operation: Operation, intent: Intent) -> None:
        data: JsonObject = {"reason": WINDOW_CLOSED}
        if await self._mark_once(Operation.close_reconcile, operation, intent.agent_id, data):
            await self._alert(
                "Исход операции не подтверждён, автоматическая сверка остановлена",
                operation,
                WINDOW_CLOSED,
            )

    async def _mark_once(
        self,
        mark: Callable[[Operation, datetime], bool],
        operation: Operation,
        agent_id: str,
        data: JsonObject,
        event: AuditEventType = AuditEventType.OPERATION_UNKNOWN,
    ) -> bool:
        """Отметка и событие журнала — в одной транзакции; False, если отметка уже есть
        или операция успела выйти из `unknown`."""
        async with self._uow() as uow:
            current = await uow.operations.get_for_update(operation.id)
            if current is None or current.status is not S.UNKNOWN:
                return False
            if not mark(current, self._clock.now()):
                return False
            await uow.operations.save(current)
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
    ни окно, ни остановка, ни перепроверка политики её не ограничивают — только подмена params."""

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
        _check_unknown(intent)
        if not await self._params_intact(intent):
            async with self._uow() as uow:
                await _write(
                    self._audit,
                    uow,
                    AuditEventType.PARAMS_MISMATCH,
                    operation,
                    intent.agent_id,
                    {"reason": REPLAY, "stored": True},
                    actor=by,
                    request_id=request_id,
                )
                await uow.commit()
            raise ParamsMismatchError(
                details={"intent_id": intent.id, "operation_id": operation.id, "stored": True}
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


def _check_unknown(intent: Intent) -> None:
    """До запроса к цели: исход для противоречащих друг другу строк записать нельзя."""
    if intent.status is not IntentStatus.UNKNOWN:
        details: JsonObject = {"record": "intent", "id": intent.id}
        raise RecordDamagedError(details=details)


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
