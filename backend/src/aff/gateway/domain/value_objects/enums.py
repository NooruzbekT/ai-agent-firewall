from __future__ import annotations

from enum import StrEnum


class IntentStatus(StrEnum):
    DENIED = "denied"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    INVALIDATED = "invalidated"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    ROLLED_BACK = "rolled_back"


class ClosedReason(StrEnum):
    """Почему заявка стала `invalidated`."""

    PARAMS_MISMATCH = "params_mismatch"
    POLICY_CHANGED = "policy_changed"
    REVOKED_BY_ADMIN = "revoked_by_admin"


class OperationStatus(StrEnum):
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"
    ROLLBACK_FAILED = "rollback_failed"


class TokenStatus(StrEnum):
    ISSUED = "issued"
    USED = "used"
    REVOKED = "revoked"
    EXPIRED = "expired"


class Simulation(StrEnum):
    NATIVE = "native"
    SNAPSHOT = "snapshot"
    NONE = "none"


class Reversibility(StrEnum):
    COMPENSATABLE = "compensatable"
    IRREVERSIBLE = "irreversible"
