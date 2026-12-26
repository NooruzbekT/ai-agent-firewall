from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import ClassVar


class ErrorCode(StrEnum):
    UNAUTHORIZED = "unauthorized"
    VALIDATION_ERROR = "validation_error"
    UNKNOWN_ACTION = "unknown_action"
    INTENT_NOT_FOUND = "intent_not_found"
    OPERATION_NOT_FOUND = "operation_not_found"
    CONNECTOR_NOT_FOUND = "connector_not_found"
    RESOURCE_NOT_FOUND = "resource_not_found"
    INTENT_DENIED = "intent_denied"
    READ_DENIED = "read_denied"
    APPROVAL_PENDING = "approval_pending"
    TOKEN_MISSING = "token_missing"
    TOKEN_INVALID = "token_invalid"
    TOKEN_EXPIRED = "token_expired"
    TOKEN_INTENT_MISMATCH = "token_intent_mismatch"
    TOKEN_ALREADY_USED = "token_already_used"
    TOKEN_REVOKED = "token_revoked"
    PARAMS_MISMATCH = "params_mismatch"
    POLICY_CHANGED = "policy_changed"
    PREVIEW_CHANGED = "preview_changed"
    INVALID_STATE = "invalid_state"
    IRREVERSIBLE = "irreversible"
    STATE_CHANGED = "state_changed"
    CONNECTOR_UNAVAILABLE = "connector_unavailable"
    UPSTREAM_ERROR = "upstream_error"
    DEMO_MODE_DISABLED = "demo_mode_disabled"
    TOO_MANY_PENDING = "too_many_pending"
    RATE_LIMITED = "rate_limited"
    STORAGE_BUSY = "storage_busy"
    RECORD_DAMAGED = "record_damaged"


MAX_FIELD_ERRORS = 20
MAX_FIELD_TEXT = 200


def field_errors(errors: Iterable[tuple[str, str]]) -> dict[str, object]:
    """Детали ошибки валидации ограниченного размера: идут в ответ и в аудит."""
    shown: list[object] = []
    omitted = 0
    for field, message in errors:
        if len(shown) < MAX_FIELD_ERRORS:
            shown.append({"field": field[:MAX_FIELD_TEXT], "message": message[:MAX_FIELD_TEXT]})
        else:
            omitted += 1
    return {"errors": shown, "omitted": omitted} if omitted else {"errors": shown}


class DomainError(Exception):
    code: ClassVar[ErrorCode]
    default_message: ClassVar[str] = "Domain error"

    def __init__(
        self, message: str | None = None, details: Mapping[str, object] | None = None
    ) -> None:
        self.message = message or self.default_message
        self.details: dict[str, object] = dict(details or {})
        super().__init__(self.message)


class StorageBusyError(DomainError):
    code = ErrorCode.STORAGE_BUSY
    default_message = "Storage is busy, retry later"


class RecordDamagedError(DomainError):
    """Строку правили в обход шлюза; о ней сообщает проверка журнала."""

    code = ErrorCode.RECORD_DAMAGED
    default_message = "Stored record is damaged"


class UnauthorizedError(DomainError):
    code = ErrorCode.UNAUTHORIZED
    default_message = "Missing or invalid API key"


class InvalidParamsError(DomainError):
    code = ErrorCode.VALIDATION_ERROR
    default_message = "Parameters failed validation"


class UnknownActionError(DomainError):
    code = ErrorCode.UNKNOWN_ACTION
    default_message = "Unknown action"


class IntentNotFoundError(DomainError):
    code = ErrorCode.INTENT_NOT_FOUND
    default_message = "Intent not found"


class OperationNotFoundError(DomainError):
    code = ErrorCode.OPERATION_NOT_FOUND
    default_message = "Operation not found"


class ReadDeniedError(DomainError):
    code = ErrorCode.READ_DENIED
    default_message = "Policy does not allow reading this resource"


class IntentDeniedError(DomainError):
    code = ErrorCode.INTENT_DENIED
    default_message = "Intent was denied"


class TooManyPendingError(DomainError):
    code = ErrorCode.TOO_MANY_PENDING
    default_message = "Too many intents were opened in a row; slots free up as they expire"


class RateLimitedError(DomainError):
    code = ErrorCode.RATE_LIMITED
    default_message = "Too many requests: retry later"

    def __init__(self, *, retry_after: int) -> None:
        super().__init__(details={"retry_after_seconds": retry_after})
        self.retry_after = retry_after


class ApprovalPendingError(DomainError):
    code = ErrorCode.APPROVAL_PENDING
    default_message = "Intent is waiting for human approval"


class TokenMissingError(DomainError):
    code = ErrorCode.TOKEN_MISSING
    default_message = "Intent token is required"


class TokenInvalidError(DomainError):
    code = ErrorCode.TOKEN_INVALID
    default_message = "Intent token is malformed or has a bad signature"


class TokenExpiredError(DomainError):
    code = ErrorCode.TOKEN_EXPIRED
    default_message = "Intent token has expired"


class TokenIntentMismatchError(DomainError):
    code = ErrorCode.TOKEN_INTENT_MISMATCH
    default_message = "Intent token belongs to another intent or action"


class TokenAlreadyUsedError(DomainError):
    code = ErrorCode.TOKEN_ALREADY_USED
    default_message = "Intent token has already been used"


class TokenRevokedError(DomainError):
    code = ErrorCode.TOKEN_REVOKED
    default_message = "Intent token has been revoked"


class ParamsMismatchError(DomainError):
    code = ErrorCode.PARAMS_MISMATCH
    default_message = "Parameters differ from the approved intent"


class PolicyChangedError(DomainError):
    code = ErrorCode.POLICY_CHANGED
    default_message = "The current policy no longer allows this intent"


class PreviewChangedError(DomainError):
    """Заявка остаётся `pending_approval`: человек смотрит новый предпросмотр и решает снова."""

    code = ErrorCode.PREVIEW_CHANGED
    default_message = "The preview has changed since it was shown; review it and decide again"


class InvalidStateError(DomainError):
    code = ErrorCode.INVALID_STATE
    default_message = "Transition is not allowed in the current state"


class IrreversibleError(DomainError):
    code = ErrorCode.IRREVERSIBLE
    default_message = "Action is irreversible and cannot be rolled back"


class StateChangedError(DomainError):
    code = ErrorCode.STATE_CHANGED
    default_message = "Target state changed after the operation; rollback would overwrite it"


class ConnectorUnavailableError(DomainError):
    code = ErrorCode.CONNECTOR_UNAVAILABLE
    default_message = "Target system is unavailable"


class UpstreamError(DomainError):
    code = ErrorCode.UPSTREAM_ERROR
    default_message = "Target system returned an error"


class ConnectorNotFoundError(DomainError):
    code = ErrorCode.CONNECTOR_NOT_FOUND
    default_message = "Connector not found"


class ResourceNotFoundError(DomainError):
    code = ErrorCode.RESOURCE_NOT_FOUND
    default_message = "Resource not found"


class DemoModeDisabledError(DomainError):
    code = ErrorCode.DEMO_MODE_DISABLED
    default_message = "Available only in demo mode"
