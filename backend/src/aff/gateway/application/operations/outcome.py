from __future__ import annotations

from datetime import datetime

from aff.gateway.application.notify import alert_once
from aff.gateway.domain.connectors import CONNECTOR_UNAVAILABLE, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.shared.jsontypes import JsonObject, JsonValue

type Events = list[tuple[AuditEventType, JsonObject]]

LATE_SUCCESS = "late_success"
LATE_SUCCESS_KEY = "alert:late_success:"

_TARGET = {
    ExecutionOutcome.SUCCEEDED: OperationStatus.EXECUTED,
    ExecutionOutcome.FAILED: OperationStatus.FAILED,
    ExecutionOutcome.UNKNOWN: OperationStatus.UNKNOWN,
}


def is_conclusive(result: ExecutionResult) -> bool:
    """Отказ соединения или отказ шлюзу при повторе ничего не говорит о первой попытке."""
    if result.outcome is ExecutionOutcome.UNKNOWN or result.refused:
        return False
    return not (result.outcome is ExecutionOutcome.FAILED and result.error == CONNECTOR_UNAVAILABLE)


def apply_outcome(
    intent: Intent, operation: Operation, result: ExecutionResult, now: datetime
) -> Events:
    """Пустой список — исход уже записан другим путём (execute или сверкой). Успех после
    записанного отказа применяется: действие у цели исполнено, и без данных компенсации его
    нельзя было бы откатить."""
    settled = _settled_as(operation)
    if not operation.can_transition(_TARGET[result.outcome]):
        return []
    match result.outcome:
        case ExecutionOutcome.SUCCEEDED:
            operation.mark_executed(
                now,
                external_ref=result.external_ref,
                result=result.data,
                compensation_data=result.compensation_data,
            )
            intent.mark_executed(now)
            executed: dict[str, JsonValue] = {"external_ref": result.external_ref}
            if settled is not None:
                executed |= {"reason": LATE_SUCCESS, "after": settled}
            return [(AuditEventType.OPERATION_EXECUTED, executed)]
        case ExecutionOutcome.FAILED:
            operation.mark_failed(now, {"error": result.error, "data": result.data})
            intent.mark_failed(now)
            events: Events = [(AuditEventType.OPERATION_FAILED, {"error": result.error})]
            if result.error == CONNECTOR_UNAVAILABLE:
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


def _settled_as(operation: Operation) -> str | None:
    """Чем операция уже считалась законченной до прихода исхода; None — ещё ничем."""
    if operation.status is OperationStatus.FAILED:
        return "failed"
    if operation.reconcile.stopped_at is not None:
        return "stopped"
    return "window_closed" if operation.reconcile.closed_at is not None else None


def is_late_success(events: Events) -> bool:
    return any(data.get("reason") == LATE_SUCCESS for _, data in events)


async def alert_late_success(
    uow: UnitOfWorkFactory, notifier: ApprovalNotifier, operation: Operation
) -> None:
    """Операцию уже считали неисполненной: действие могли повторить новой заявкой."""
    await alert_once(
        uow,
        notifier,
        LATE_SUCCESS_KEY + operation.id,
        "Операция исполнена, хотя уже считалась закрытой: проверьте, не повторена ли она",
        {
            "operation_id": operation.id,
            "intent_id": operation.intent_id,
            "action": str(operation.action),
            "reason": LATE_SUCCESS,
        },
    )
