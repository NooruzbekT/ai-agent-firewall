from __future__ import annotations

from datetime import datetime

from aff.gateway.domain.connectors import CONNECTOR_UNAVAILABLE, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.shared.jsontypes import JsonObject

type Events = list[tuple[AuditEventType, JsonObject]]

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
    """Пустой список — исход уже записан другим путём (execute или сверкой)."""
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
            return [(AuditEventType.OPERATION_EXECUTED, {"external_ref": result.external_ref})]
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
