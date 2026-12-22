from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aff.gateway.domain.errors import (
    ApprovalPendingError,
    IntentDeniedError,
    InvalidStateError,
)
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.gateway.domain.value_objects.preview import Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment
from aff.shared.jsontypes import JsonObject

S = IntentStatus

# Статусы, которых нет в таблице, терминальные.
INTENT_TRANSITIONS: dict[IntentStatus, frozenset[IntentStatus]] = {
    S.PENDING_APPROVAL: frozenset({S.APPROVED, S.REJECTED, S.EXPIRED, S.INVALIDATED}),
    S.APPROVED: frozenset({S.EXECUTING, S.INVALIDATED, S.EXPIRED}),
    S.EXECUTING: frozenset({S.EXECUTED, S.FAILED, S.UNKNOWN}),
    S.UNKNOWN: frozenset({S.EXECUTED, S.FAILED}),
    S.EXECUTED: frozenset({S.ROLLED_BACK}),
}

_INITIAL_STATUS = {
    Effect.DENY: S.DENIED,
    Effect.REQUIRE_APPROVAL: S.PENDING_APPROVAL,
    Effect.ALLOW: S.APPROVED,
}


@dataclass(slots=True)
class Intent:
    id: str
    agent_id: str
    action: ActionName
    params: JsonObject
    params_hash: ParamsFingerprint
    status: IntentStatus
    decision: Decision
    preview: Preview
    risk: RiskAssessment
    created_at: datetime
    updated_at: datetime
    reason: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        self.status = IntentStatus(self.status)

    @classmethod
    def create(
        cls,
        *,
        id: str,
        agent_id: str,
        action: ActionName,
        params: JsonObject,
        decision: Decision,
        preview: Preview,
        risk: RiskAssessment,
        now: datetime,
        reason: str | None = None,
        expires_at: datetime | None = None,
    ) -> Intent:
        return cls(
            id=id,
            agent_id=agent_id,
            action=action,
            params=params,
            params_hash=ParamsFingerprint.of(action, params),
            status=_INITIAL_STATUS[decision.effect],
            decision=decision,
            preview=preview,
            risk=risk,
            created_at=now,
            updated_at=now,
            reason=reason,
            expires_at=expires_at,
        )

    @property
    def is_terminal(self) -> bool:
        return self.status not in INTENT_TRANSITIONS

    def can_transition(self, to: IntentStatus) -> bool:
        return to in INTENT_TRANSITIONS.get(self.status, frozenset())

    def ensure_can_move(self, to: IntentStatus) -> None:
        if not self.can_transition(to):
            raise InvalidStateError(
                f"Intent cannot move from {self.status} to {to}",
                {"intent_id": self.id, "from": str(self.status), "to": str(to)},
            )

    def _transition(self, to: IntentStatus, at: datetime) -> None:
        self.ensure_can_move(to)
        self.status = to
        self.updated_at = at

    def approve(self, by: str, at: datetime) -> None:
        self._transition(S.APPROVED, at)
        self.decided_by = by
        self.decided_at = at

    def reject(self, by: str, at: datetime) -> None:
        self._transition(S.REJECTED, at)
        self.decided_by = by
        self.decided_at = at

    def expire(self, at: datetime) -> None:
        self._transition(S.EXPIRED, at)

    def invalidate(self, at: datetime) -> None:
        self._transition(S.INVALIDATED, at)

    def start_execution(self, at: datetime) -> None:
        self._transition(S.EXECUTING, at)

    def mark_executed(self, at: datetime) -> None:
        self._transition(S.EXECUTED, at)

    def mark_failed(self, at: datetime) -> None:
        self._transition(S.FAILED, at)

    def mark_unknown(self, at: datetime) -> None:
        self._transition(S.UNKNOWN, at)

    def mark_rolled_back(self, at: datetime) -> None:
        self._transition(S.ROLLED_BACK, at)

    def bind_token_expiry(self, expires_at: datetime) -> None:
        """Одобренная заявка истекает вместе со своим токеном."""
        if self.status is not S.APPROVED:
            raise InvalidStateError(
                f"Token can be bound only to an approved intent, not {self.status}",
                {"intent_id": self.id, "status": str(self.status)},
            )
        self.expires_at = expires_at

    def assert_executable(self) -> None:
        """Вызывается после проверок токена, поэтому ошибки токена приоритетнее."""
        if self.status is S.APPROVED:
            return
        details = {"intent_id": self.id, "status": str(self.status)}
        if self.status is S.DENIED:
            raise IntentDeniedError(details=details)
        if self.status is S.PENDING_APPROVAL:
            raise ApprovalPendingError(details=details)
        raise InvalidStateError(f"Intent is {self.status} and cannot be executed", details)
