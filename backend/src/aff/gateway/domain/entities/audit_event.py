from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from aff.shared.jsontypes import JsonObject


class AuditEventType(StrEnum):
    AGENT_REQUEST = "agent_request"
    AUTH_FAILED = "auth_failed"
    POLICY_EVALUATED = "policy_evaluated"
    SHADOW_EXECUTED = "shadow_executed"
    INTENT_DENIED = "intent_denied"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_REJECTED = "approval_rejected"
    APPROVAL_EXPIRED = "approval_expired"
    TOKEN_ISSUED = "token_issued"
    TOKEN_REJECTED = "token_rejected"
    TOKEN_REUSE_ATTEMPT = "token_reuse_attempt"
    PARAMS_MISMATCH = "params_mismatch"
    TOKEN_REVOKED = "token_revoked"
    OPERATION_EXECUTED = "operation_executed"
    OPERATION_FAILED = "operation_failed"
    ROLLBACK_REQUESTED = "rollback_requested"
    ROLLBACK_COMPLETED = "rollback_completed"
    ROLLBACK_FAILED = "rollback_failed"
    BYPASS_ATTEMPT_BLOCKED = "bypass_attempt_blocked"
    SHADOW_FAILED = "shadow_failed"
    OPERATION_UNKNOWN = "operation_unknown"
    CONNECTOR_UNAVAILABLE = "connector_unavailable"
    POLICY_RELOADED = "policy_reloaded"
    POLICY_CHANGED = "policy_changed"
    PREVIEW_CHANGED = "preview_changed"
    OPERATION_STARTED = "operation_started"
    INTENT_EXPIRED = "intent_expired"
    INTENT_CANCELLED = "intent_cancelled"
    CHAOS_CHANGED = "chaos_changed"
    DEMO_RESET = "demo_reset"


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Событие до включения в цепочку; `seq`, `prev_hash` и `hash` есть только у AuditRecord."""

    id: str
    ts: datetime
    event: AuditEventType
    actor: str
    data: JsonObject = field(default_factory=dict)
    agent_id: str | None = None
    intent_id: str | None = None
    operation_id: str | None = None
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class AuditRecord:
    seq: int
    event: AuditEvent
    prev_hash: str
    hash: str


@dataclass(frozen=True, slots=True)
class ChainHead:
    """Последняя проверенная запись; следующая проверка может продолжить после неё."""

    seq: int
    hash: str
    checked: int


class MismatchReason(StrEnum):
    """Чем строки заявки и операции расходятся с журналом."""

    PARAMS_CHANGED = "params_changed"
    STATUS_CHANGED = "status_changed"
    DECISION_CHANGED = "decision_changed"
    OPERATION_CHANGED = "operation_changed"
    UNRECORDED = "unrecorded"
    MISSING = "missing"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class StateMismatch:
    intent_id: str
    reason: MismatchReason


class AuditProblem(StrEnum):
    CHAIN = "chain"
    ANCHOR = "anchor"
    STATE = "state"
    # Проверка сорвалась: о самом журнале ничего не известно.
    NOT_CONFIRMED = "not_confirmed"


@dataclass(frozen=True, slots=True)
class ChainVerification:
    valid: bool
    checked: int
    broken_at: int | None = None
    head: ChainHead | None = None
    anchor_mismatch: bool = False
    state_checked: int = 0
    mismatches: tuple[StateMismatch, ...] = ()
    confirmed: bool = True

    @property
    def problem(self) -> AuditProblem | None:
        if self.valid:
            return None
        if not self.confirmed:
            return AuditProblem.NOT_CONFIRMED
        if self.mismatches:
            return AuditProblem.STATE
        return AuditProblem.ANCHOR if self.anchor_mismatch else AuditProblem.CHAIN


@dataclass(frozen=True, slots=True)
class AuditAnchor:
    """Голова цепочки, сохранённая вне БД журнала; `mac` — HMAC ключом журнала."""

    seq: int
    hash: str
    at: datetime
    mac: str
