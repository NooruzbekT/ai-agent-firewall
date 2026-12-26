from __future__ import annotations

from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from aff.gateway.application.intents.preview import invalid_fields
from aff.gateway.domain.errors import DomainError, ErrorCode, RateLimitedError, field_errors
from aff.gateway.presentation.http.deps import audit_rejected_call
from aff.gateway.presentation.http.middleware import REQUEST_ID_HEADER, request_id_of
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.gateway.presentation.http.schemas.errors import ErrorBody, ErrorView
from aff.shared.logging import get_logger, log_context

_log = get_logger(__name__)
INTERNAL_ERROR = "internal_error"

STATUS: Final[dict[ErrorCode, int]] = {
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.UNKNOWN_ACTION: 404,
    ErrorCode.INTENT_NOT_FOUND: 404,
    ErrorCode.OPERATION_NOT_FOUND: 404,
    ErrorCode.CONNECTOR_NOT_FOUND: 404,
    ErrorCode.RESOURCE_NOT_FOUND: 404,
    ErrorCode.INTENT_DENIED: 403,
    ErrorCode.READ_DENIED: 403,
    ErrorCode.APPROVAL_PENDING: 409,
    ErrorCode.TOKEN_MISSING: 401,
    ErrorCode.TOKEN_INVALID: 401,
    ErrorCode.TOKEN_EXPIRED: 401,
    ErrorCode.TOKEN_INTENT_MISMATCH: 409,
    ErrorCode.TOKEN_ALREADY_USED: 409,
    ErrorCode.TOKEN_REVOKED: 409,
    ErrorCode.PARAMS_MISMATCH: 409,
    ErrorCode.POLICY_CHANGED: 409,
    ErrorCode.PREVIEW_CHANGED: 409,
    ErrorCode.INVALID_STATE: 409,
    ErrorCode.IRREVERSIBLE: 409,
    ErrorCode.STATE_CHANGED: 409,
    ErrorCode.CONNECTOR_UNAVAILABLE: 502,
    ErrorCode.UPSTREAM_ERROR: 502,
    ErrorCode.DEMO_MODE_DISABLED: 403,
    ErrorCode.TOO_MANY_PENDING: 429,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.STORAGE_BUSY: 503,
    ErrorCode.RECORD_DAMAGED: 409,
}


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    request_id = request_id_of(request.scope)
    body = ErrorView(
        error=ErrorBody(
            code=code, message=message, details=jsonable(details or {}), request_id=request_id
        )
    )
    # Ставится и здесь: ответы на необработанные ошибки обходят RequestIdMiddleware.
    headers = {REQUEST_ID_HEADER: request_id} if request_id else None
    return JSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)


async def _domain(request: Request, exc: DomainError) -> JSONResponse:
    response = error_response(request, STATUS[exc.code], str(exc.code), exc.message, exc.details)
    if isinstance(exc, RateLimitedError):
        response.headers["Retry-After"] = str(exc.retry_after)
    return response


async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Только пути полей и сообщения: эхо отклонённого ввода может раскрыть секреты или PII.
    details = field_errors(
        (".".join(str(p) for p in err.get("loc", ())), str(err.get("msg", "")))
        for err in exc.errors()
    )
    code = str(ErrorCode.VALIDATION_ERROR)
    await audit_rejected_call(request, code, {"fields": invalid_fields(details)})
    return error_response(request, 422, code, "Request validation failed", details)


async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large"}.get(
        exc.status_code, "http_error"
    )
    await audit_rejected_call(request, code, {})
    return error_response(request, exc.status_code, code, str(exc.detail))


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    # Обработчик работает снаружи RequestIdMiddleware: его контекст лога уже снят.
    with log_context(request_id=request_id_of(request.scope)):
        _log.exception("unhandled_error", path=request.url.path)
        try:
            await audit_rejected_call(request, INTERNAL_ERROR, {})
        except Exception:
            # Сбой часто в самой БД: ответ 500 важнее записи в аудит.
            _log.exception("unhandled_error_not_audited")
    return error_response(request, 500, INTERNAL_ERROR, "Internal server error")


def install_error_handlers(app: FastAPI) -> None:
    app.exception_handler(DomainError)(_domain)
    app.exception_handler(RequestValidationError)(_validation)
    app.exception_handler(StarletteHTTPException)(_http)
    app.exception_handler(Exception)(_unhandled)
