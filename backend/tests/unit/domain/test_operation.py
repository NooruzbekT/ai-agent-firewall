from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from aff.gateway.domain.entities.operation import OPERATION_TRANSITIONS, Operation
from aff.gateway.domain.errors import InvalidStateError
from aff.gateway.domain.value_objects.enums import OperationStatus as S
from tests.fakes.system import FixedClock
from tests.unit.domain.helpers import OperationFactory

type Move = Callable[[Operation, FixedClock], None]

MOVES: dict[S, Move] = {
    S.EXECUTED: lambda o, c: o.mark_executed(
        c.now(), external_ref="trf_1", result={"ok": True}, compensation_data={"id": "trf_1"}
    ),
    S.FAILED: lambda o, c: o.mark_failed(c.now(), {"error": "insufficient_funds"}),
    S.UNKNOWN: lambda o, c: o.mark_unknown(c.now()),
    S.ROLLING_BACK: lambda o, c: o.start_rollback(c.now()),
    S.ROLLED_BACK: lambda o, c: o.mark_rolled_back(c.now(), {"reversal": "trf_2"}),
    S.ROLLBACK_FAILED: lambda o, c: o.mark_rollback_failed(c.now(), {"error": "500"}),
}

ALLOWED = [(src, dst) for src, dsts in OPERATION_TRANSITIONS.items() for dst in sorted(dsts)]
FORBIDDEN = [
    (src, dst)
    for src in S
    for dst in MOVES
    if dst not in OPERATION_TRANSITIONS.get(src, frozenset())
]


def test_start_is_executing(make_operation: OperationFactory) -> None:
    op = make_operation()
    assert op.status is S.EXECUTING
    assert op.executed_at is None


def test_terminal_statuses() -> None:
    assert set(S) - set(OPERATION_TRANSITIONS) == {S.FAILED, S.ROLLED_BACK}


@pytest.mark.parametrize(("src", "dst"), ALLOWED, ids=lambda s: str(s))
def test_allowed_transition(
    make_operation: OperationFactory, clock: FixedClock, src: S, dst: S
) -> None:
    op = make_operation(status=src)
    clock.advance(1)
    MOVES[dst](op, clock)
    assert op.status is dst
    assert op.updated_at == clock.now()


@pytest.mark.parametrize(("src", "dst"), FORBIDDEN, ids=lambda s: str(s))
def test_forbidden_transition(
    make_operation: OperationFactory, clock: FixedClock, src: S, dst: S
) -> None:
    op = make_operation(status=src)
    with pytest.raises(InvalidStateError):
        MOVES[dst](op, clock)
    assert op.status is src


def test_execute_stores_compensation_data(
    make_operation: OperationFactory, clock: FixedClock
) -> None:
    op = make_operation()
    MOVES[S.EXECUTED](op, clock)
    assert op.external_ref == "trf_1"
    assert op.compensation_data == {"id": "trf_1"}
    assert op.executed_at == clock.now()


def test_rollback_failure_is_retryable(make_operation: OperationFactory, clock: FixedClock) -> None:
    op = make_operation(status=S.EXECUTED)
    op.start_rollback(clock.now())
    op.mark_rollback_failed(clock.now(), {"error": "500"})
    op.start_rollback(clock.advance(10))
    op.mark_rolled_back(clock.now(), {"reversal": "trf_2"})
    assert op.status is S.ROLLED_BACK
    assert op.rolled_back_at == clock.now()
    assert op.compensation_result == {"reversal": "trf_2"}


def test_double_rollback_rejected(make_operation: OperationFactory, clock: FixedClock) -> None:
    op = make_operation(status=S.ROLLED_BACK)
    with pytest.raises(InvalidStateError):
        op.start_rollback(clock.now())


def test_unknown_reconciles_to_executed(
    make_operation: OperationFactory, clock: FixedClock
) -> None:
    op = make_operation()
    op.mark_unknown(clock.now())
    MOVES[S.EXECUTED](op, clock)
    assert op.status is S.EXECUTED


def test_string_status_from_storage_is_coerced(make_operation: OperationFactory) -> None:
    restored = replace(make_operation(), status="rolled_back")  # type: ignore[arg-type]
    assert restored.status is S.ROLLED_BACK
