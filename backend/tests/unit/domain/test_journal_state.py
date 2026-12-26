from __future__ import annotations

from dataclasses import replace

import pytest

from aff.gateway.domain.entities.audit_event import AuditEvent, MismatchReason
from aff.gateway.domain.entities.audit_event import AuditEventType as E
from aff.gateway.domain.services.journal_state import StoredState, mismatch, replay
from aff.shared.jsontypes import JsonObject
from tests.fakes.system import DEFAULT_NOW

HASH = "a" * 64
STORED = StoredState(
    intent_id="int_1",
    agent_id="demo",
    status="approved",
    params_hash=HASH,
    actual_hash=HASH,
    effect="allow",
)
APPROVED = replace(STORED, effect="require_approval", decided_by="telegram:1")
EXECUTED = replace(
    APPROVED,
    status="executed",
    operation_id="op_1",
    operation_status="executed",
    operation_hash=HASH,
    external_ref="trf_1",
)


def event(kind: E, actor: str = "gateway", **data: object) -> AuditEvent:
    operation_id = "op_1" if kind.startswith(("operation", "rollback")) else None
    payload: JsonObject = data  # type: ignore[assignment]
    return AuditEvent("evt", DEFAULT_NOW, kind, actor, payload, "demo", "int_1", operation_id)


def created(effect: str) -> AuditEvent:
    return event(E.POLICY_EVALUATED, params_hash=HASH, decision={"effect": effect})


GRANTED = event(E.APPROVAL_GRANTED, "telegram:1", by="telegram:1")
STARTED = event(E.OPERATION_STARTED)
SUCCEEDED = event(E.OPERATION_EXECUTED, external_ref="trf_1")
HUMAN = [created("require_approval"), GRANTED]
RUN = [*HUMAN, STARTED, SUCCEEDED]


@pytest.mark.parametrize(
    ("events", "stored"),
    [
        ([created("allow")], STORED),
        ([created("deny")], replace(STORED, effect="deny", status="denied")),
        (HUMAN, APPROVED),
        ([*HUMAN, event(E.INTENT_EXPIRED)], replace(APPROVED, status="expired")),
        ([*HUMAN, event(E.INTENT_CANCELLED)], replace(APPROVED, status="cancelled")),
        (
            [*HUMAN, event(E.POLICY_CHANGED), event(E.TOKEN_REVOKED)],
            replace(APPROVED, status="invalidated"),
        ),
        (RUN, EXECUTED),
        (
            [*HUMAN, STARTED, event(E.OPERATION_FAILED), SUCCEEDED],
            EXECUTED,
        ),
        (
            [
                *HUMAN,
                STARTED,
                event(E.OPERATION_UNKNOWN, reason="reconcile_stopped"),
                event(E.OPERATION_UNKNOWN, reason="stuck_executing"),
                event(E.POLICY_CHANGED, reason="reconcile_replay"),
                event(E.OPERATION_UNKNOWN, reason="reconcile_window_closed"),
            ],
            replace(EXECUTED, status="unknown", operation_status="unknown", external_ref=None),
        ),
        (
            [*RUN, event(E.ROLLBACK_REQUESTED), event(E.ROLLBACK_FAILED)],
            replace(EXECUTED, operation_status="rollback_failed"),
        ),
        (
            # Сверка сочла откат прерванным, а он дошёл.
            [
                *RUN,
                event(E.ROLLBACK_REQUESTED),
                event(E.ROLLBACK_FAILED),
                event(E.ROLLBACK_COMPLETED),
            ],
            replace(EXECUTED, status="rolled_back", operation_status="rolled_back"),
        ),
    ],
)
def test_rows_written_by_the_gateway_match(events: list[AuditEvent], stored: StoredState) -> None:
    assert mismatch(stored, replay(events)) is None


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"params_hash": "b" * 64}, MismatchReason.PARAMS_CHANGED),
        ({"actual_hash": "b" * 64}, MismatchReason.PARAMS_CHANGED),
        ({"operation_hash": "b" * 64}, MismatchReason.PARAMS_CHANGED),
        ({"actual_hash": ""}, MismatchReason.PARAMS_CHANGED),
        ({"decided_by": "telegram:2"}, MismatchReason.DECISION_CHANGED),
        ({"decided_by": None}, MismatchReason.DECISION_CHANGED),
        ({"effect": "allow"}, MismatchReason.DECISION_CHANGED),
        ({"agent_id": "other"}, MismatchReason.DECISION_CHANGED),
        ({"status": "failed"}, MismatchReason.STATUS_CHANGED),
        ({"operation_status": "rolled_back"}, MismatchReason.OPERATION_CHANGED),
        ({"external_ref": "trf_9"}, MismatchReason.OPERATION_CHANGED),
        ({"operation_id": None}, MismatchReason.OPERATION_CHANGED),
    ],
)
def test_edited_row_is_a_mismatch(changes: dict[str, str | None], reason: MismatchReason) -> None:
    assert mismatch(replace(EXECUTED, **changes), replay(RUN)) is reason  # type: ignore[arg-type]


def test_execution_without_the_approval_is_a_mismatch() -> None:
    """Статус подменён до исполнения, само исполнение записал шлюз: итоговый статус сходится,
    но перехода из ожидания в исполнение нет."""
    journal = replay([created("require_approval"), STARTED, SUCCEEDED])

    assert mismatch(replace(EXECUTED, decided_by=None), journal) is MismatchReason.STATUS_CHANGED


@pytest.mark.parametrize(
    ("events", "stored"),
    [
        ([*HUMAN, STARTED, STARTED, SUCCEEDED], EXECUTED),
        (
            [*RUN, event(E.ROLLBACK_FAILED)],
            replace(EXECUTED, operation_status="rollback_failed"),
        ),
    ],
    ids=["second-operation", "rollback-was-not-requested"],
)
def test_impossible_operation_move_is_a_mismatch(
    events: list[AuditEvent], stored: StoredState
) -> None:
    assert mismatch(stored, replay(events)) is MismatchReason.STATUS_CHANGED


def test_intent_without_creation_event_is_unrecorded() -> None:
    assert replay([GRANTED]) is None
    assert mismatch(STORED, None) is MismatchReason.UNRECORDED
