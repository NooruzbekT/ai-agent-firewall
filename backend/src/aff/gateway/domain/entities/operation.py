from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from aff.gateway.domain.errors import InvalidStateError
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.shared.jsontypes import JsonObject

S = OperationStatus

# Статусы, которых нет в таблице, терминальные. `failed -> executed` — поздний успех: цель
# исполнила действие, хотя отказ уже записан.
OPERATION_TRANSITIONS: dict[OperationStatus, frozenset[OperationStatus]] = {
    S.EXECUTING: frozenset({S.EXECUTED, S.FAILED, S.UNKNOWN}),
    S.UNKNOWN: frozenset({S.EXECUTED, S.FAILED}),
    S.FAILED: frozenset({S.EXECUTED}),
    S.EXECUTED: frozenset({S.ROLLING_BACK}),
    S.ROLLING_BACK: frozenset({S.ROLLED_BACK, S.ROLLBACK_FAILED}),
    S.ROLLBACK_FAILED: frozenset({S.ROLLING_BACK}),
}


@dataclass(slots=True)
class ReconcileState:
    """Ход сверки `unknown`-операции. На `updated_at` операции не влияет: от него считается
    окно автоматической сверки."""

    attempts: int = 0
    next_at: datetime | None = None
    stopped_at: datetime | None = None
    blocked_at: datetime | None = None
    closed_at: datetime | None = None


@dataclass(slots=True)
class Operation:
    id: str
    intent_id: str
    action: ActionName
    params: JsonObject
    status: OperationStatus
    updated_at: datetime
    external_ref: str | None = None
    result: JsonObject = field(default_factory=dict)
    compensation_data: JsonObject = field(default_factory=dict)
    compensation_result: JsonObject | None = None
    executed_at: datetime | None = None
    rolled_back_at: datetime | None = None
    reconcile: ReconcileState = field(default_factory=ReconcileState)

    def __post_init__(self) -> None:
        self.status = OperationStatus(self.status)

    @classmethod
    def start(
        cls, *, id: str, intent_id: str, action: ActionName, params: JsonObject, now: datetime
    ) -> Operation:
        return cls(
            id=id,
            intent_id=intent_id,
            action=action,
            params=params,
            status=S.EXECUTING,
            updated_at=now,
        )

    def can_transition(self, to: OperationStatus) -> bool:
        return to in OPERATION_TRANSITIONS.get(self.status, frozenset())

    def _transition(self, to: OperationStatus, at: datetime) -> None:
        if not self.can_transition(to):
            raise InvalidStateError(
                f"Operation cannot move from {self.status} to {to}",
                {"operation_id": self.id, "from": str(self.status), "to": str(to)},
            )
        self.status = to
        self.updated_at = at

    def mark_executed(
        self,
        at: datetime,
        *,
        external_ref: str | None,
        result: JsonObject,
        compensation_data: JsonObject,
    ) -> None:
        self._transition(S.EXECUTED, at)
        self.external_ref = external_ref
        self.result = result
        self.compensation_data = compensation_data
        self.executed_at = at

    def mark_failed(self, at: datetime, result: JsonObject) -> None:
        self._transition(S.FAILED, at)
        self.result = result

    def mark_unknown(self, at: datetime) -> None:
        self._transition(S.UNKNOWN, at)

    def reconcile_due(self, now: datetime) -> bool:
        state = self.reconcile
        return (
            self.status is S.UNKNOWN
            and state.stopped_at is None
            and state.closed_at is None
            and (state.next_at is None or state.next_at <= now)
        )

    def reconcile_later(self, next_at: datetime) -> None:
        self.reconcile.attempts += 1
        self.reconcile.next_at = next_at

    def stop_reconcile(self, at: datetime) -> bool:
        """False — отметка уже стояла; так же в `block_reconcile` и `close_reconcile`."""
        fresh = self.reconcile.stopped_at is None
        self.reconcile.stopped_at = self.reconcile.stopped_at or at
        return fresh

    def block_reconcile(self, at: datetime) -> bool:
        fresh = self.reconcile.blocked_at is None
        self.reconcile.blocked_at = self.reconcile.blocked_at or at
        return fresh

    def close_reconcile(self, at: datetime) -> bool:
        fresh = self.reconcile.closed_at is None
        self.reconcile.closed_at = self.reconcile.closed_at or at
        return fresh

    def start_rollback(self, at: datetime) -> None:
        self._transition(S.ROLLING_BACK, at)

    def mark_rolled_back(self, at: datetime, compensation_result: JsonObject) -> None:
        self._transition(S.ROLLED_BACK, at)
        self.compensation_result = compensation_result
        self.rolled_back_at = at

    def mark_rollback_failed(self, at: datetime, compensation_result: JsonObject) -> None:
        self._transition(S.ROLLBACK_FAILED, at)
        self.compensation_result = compensation_result
