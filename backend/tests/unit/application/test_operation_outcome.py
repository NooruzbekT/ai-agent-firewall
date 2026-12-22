from __future__ import annotations

import pytest

from aff.gateway.application.operations.outcome import apply_outcome, is_conclusive
from aff.gateway.domain.connectors import (
    CONNECTOR_UNAVAILABLE,
    ExecutionOutcome,
    ExecutionResult,
)
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from tests.fakes.system import FixedClock
from tests.unit.domain.helpers import IntentFactory, OperationFactory

Outcome = ExecutionOutcome


@pytest.mark.parametrize(
    ("result", "conclusive"),
    [
        (ExecutionResult(Outcome.SUCCEEDED), True),
        (ExecutionResult(Outcome.FAILED, error="insufficient_funds"), True),
        (ExecutionResult(Outcome.FAILED, error=CONNECTOR_UNAVAILABLE), False),
        (ExecutionResult(Outcome.UNKNOWN, error="upstream_indeterminate"), False),
        (ExecutionResult(Outcome.FAILED, error="rate_limited", refused=True), False),
    ],
    ids=["succeeded", "rejected", "unreachable", "indeterminate", "gateway_refused"],
)
def test_only_an_answer_from_the_target_is_conclusive(
    result: ExecutionResult, conclusive: bool
) -> None:
    assert is_conclusive(result) is conclusive


@pytest.mark.parametrize(
    ("outcome", "status", "event"),
    [
        (Outcome.SUCCEEDED, OperationStatus.EXECUTED, AuditEventType.OPERATION_EXECUTED),
        (Outcome.FAILED, OperationStatus.FAILED, AuditEventType.OPERATION_FAILED),
    ],
)
def test_unknown_operation_is_resolved(
    make_intent: IntentFactory,
    make_operation: OperationFactory,
    clock: FixedClock,
    outcome: ExecutionOutcome,
    status: OperationStatus,
    event: AuditEventType,
) -> None:
    intent = make_intent(status=IntentStatus.UNKNOWN)
    operation = make_operation(OperationStatus.UNKNOWN)

    events = apply_outcome(intent, operation, ExecutionResult(outcome), clock.now())

    assert [e for e, _ in events] == [event]
    assert operation.status is status
    assert intent.status == str(status)


@pytest.mark.parametrize(
    ("current", "outcome"),
    [
        (OperationStatus.UNKNOWN, Outcome.UNKNOWN),
        (OperationStatus.EXECUTED, Outcome.SUCCEEDED),
        (OperationStatus.FAILED, Outcome.FAILED),
        (OperationStatus.ROLLED_BACK, Outcome.SUCCEEDED),
    ],
    ids=["unknown_again", "executed", "failed", "rolled_back"],
)
def test_outcome_already_recorded_is_left_alone(
    make_intent: IntentFactory,
    make_operation: OperationFactory,
    clock: FixedClock,
    current: OperationStatus,
    outcome: ExecutionOutcome,
) -> None:
    intent = make_intent(status=IntentStatus(str(current)))
    operation = make_operation(current)

    events = apply_outcome(intent, operation, ExecutionResult(outcome), clock.now())

    assert events == []
    assert operation.status is current
    assert intent.status == str(current)
