from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from aff.gateway.domain.entities.audit_event import AuditEvent, AuditEventType, MismatchReason
from aff.gateway.domain.entities.intent import INITIAL_STATUS, INTENT_TRANSITIONS
from aff.gateway.domain.entities.operation import OPERATION_TRANSITIONS
from aff.gateway.domain.errors import RecordDamagedError
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus

E = AuditEventType
I = IntentStatus  # noqa: E741
O = OperationStatus  # noqa: E741

_INTENT_MOVES = {
    E.APPROVAL_GRANTED: I.APPROVED,
    E.APPROVAL_REJECTED: I.REJECTED,
    E.APPROVAL_EXPIRED: I.EXPIRED,
    E.INTENT_EXPIRED: I.EXPIRED,
    E.INTENT_CANCELLED: I.CANCELLED,
    E.TOKEN_REVOKED: I.INVALIDATED,
    E.POLICY_CHANGED: I.INVALIDATED,
    E.OPERATION_STARTED: I.EXECUTING,
    E.OPERATION_EXECUTED: I.EXECUTED,
    E.OPERATION_FAILED: I.FAILED,
    E.OPERATION_UNKNOWN: I.UNKNOWN,
    E.ROLLBACK_COMPLETED: I.ROLLED_BACK,
}
_OPERATION_MOVES = {
    E.OPERATION_STARTED: O.EXECUTING,
    E.OPERATION_EXECUTED: O.EXECUTED,
    E.OPERATION_FAILED: O.FAILED,
    E.OPERATION_UNKNOWN: O.UNKNOWN,
    E.ROLLBACK_REQUESTED: O.ROLLING_BACK,
    E.ROLLBACK_COMPLETED: O.ROLLED_BACK,
    E.ROLLBACK_FAILED: O.ROLLBACK_FAILED,
}
# Эти события с другим `reason` — заметки о ходе сверки: статус они не меняют.
_MOVING_REASONS = {
    E.OPERATION_UNKNOWN: frozenset({None, "stuck_executing"}),
}
_NOTE_REASONS = {
    E.POLICY_CHANGED: frozenset({"reconcile_replay"}),
}
REPLAYED_EVENTS = frozenset({E.POLICY_EVALUATED, *_INTENT_MOVES, *_OPERATION_MOVES})


@dataclass(frozen=True, slots=True)
class StoredState:
    """Строки заявки и операции как есть: значения не разбираются, чтобы порча одной строки не
    прерывала проверку. `actual_hash` и `operation_hash` пересчитаны по params; "" — не
    пересчитываются. `readable` — шлюз может прочесть строки целиком."""

    intent_id: str
    agent_id: str
    status: str
    params_hash: str
    actual_hash: str
    effect: str
    decided_by: str | None = None
    operation_id: str | None = None
    operation_status: str | None = None
    operation_hash: str | None = None
    external_ref: str | None = None
    readable: bool = True


@dataclass(slots=True)
class JournalState:
    """Состояние заявки по журналу; `legal` — все переходы в нём допустимы."""

    agent_id: str | None
    params_hash: str
    effect: str
    status: IntentStatus
    decided_by: str | None = None
    operation_id: str | None = None
    operation_status: OperationStatus | None = None
    external_ref: str | None = None
    legal: bool = True

    def apply(self, event: AuditEvent) -> None:
        if not _moves(event):
            return
        if (to := _INTENT_MOVES.get(event.event)) is not None:
            self.legal &= to is self.status or to in INTENT_TRANSITIONS.get(self.status, ())
            self.status = to
        if event.event in (E.APPROVAL_GRANTED, E.APPROVAL_REJECTED):
            self.decided_by = event.actor
        if (moved := _OPERATION_MOVES.get(event.event)) is not None:
            self._move_operation(event, moved)

    def _move_operation(self, event: AuditEvent, to: OperationStatus) -> None:
        if event.event is E.OPERATION_STARTED:
            self.legal &= self.operation_id is None
            self.operation_id = event.operation_id
        else:
            self.legal &= self._reachable(to)
        if event.event is E.OPERATION_EXECUTED:
            ref = event.data.get("external_ref")
            self.external_ref = str(ref) if ref is not None else None
        self.operation_status = to

    def _reachable(self, to: OperationStatus) -> bool:
        current = self.operation_status
        if current is None:
            return False
        # Успех отката, который сверка уже сочла прерванным: повторного запроса в журнале нет.
        resumed = (current, to) == (O.ROLLBACK_FAILED, O.ROLLED_BACK)
        return to is current or resumed or to in OPERATION_TRANSITIONS.get(current, ())


def _moves(event: AuditEvent) -> bool:
    reason = event.data.get("reason")
    allowed = _MOVING_REASONS.get(event.event)
    if allowed is not None:
        return reason in allowed
    return reason not in _NOTE_REASONS.get(event.event, ())


def replay(events: Iterable[AuditEvent]) -> JournalState | None:
    """События одной заявки по порядку; None — создания заявки в журнале нет."""
    state: JournalState | None = None
    for event in events:
        if state is not None:
            state.apply(event)
        elif event.event is E.POLICY_EVALUATED:
            effect = _effect(event)
            state = JournalState(
                agent_id=event.agent_id,
                params_hash=str(event.data.get("params_hash")),
                effect=effect,
                status=INITIAL_STATUS[effect],
            )
    return state


def _effect(event: AuditEvent) -> Effect:
    decision = event.data.get("decision")
    effect = str(decision.get("effect")) if isinstance(decision, Mapping) else ""
    if effect not in set(Effect):
        raise RecordDamagedError(details={"record": "audit", "intent_id": event.intent_id})
    return Effect(effect)


def mismatch(stored: StoredState, journal: JournalState | None) -> MismatchReason | None:
    if journal is None:
        return MismatchReason.UNRECORDED
    hashes = {stored.params_hash, stored.actual_hash, stored.operation_hash}
    if hashes - {None} != {journal.params_hash}:
        return MismatchReason.PARAMS_CHANGED
    if (stored.agent_id, stored.effect, stored.decided_by) != (
        journal.agent_id,
        journal.effect,
        journal.decided_by,
    ):
        return MismatchReason.DECISION_CHANGED
    if stored.status != journal.status or not journal.legal:
        return MismatchReason.STATUS_CHANGED
    if (stored.operation_id, stored.operation_status, stored.external_ref) != (
        journal.operation_id,
        journal.operation_status,
        journal.external_ref,
    ):
        return MismatchReason.OPERATION_CHANGED
    return None if stored.readable else MismatchReason.UNREADABLE
