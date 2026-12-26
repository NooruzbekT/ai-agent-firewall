from __future__ import annotations

from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from aff.agent.domain.errors import AgentError, ErrorCode
from aff.shared.api import ErrorBody, ErrorView

STATUS: Final[dict[ErrorCode, int]] = {
    ErrorCode.RUN_NOT_FOUND: 404,
    ErrorCode.UNKNOWN_SCENARIO: 404,
    ErrorCode.TOO_MANY_RUNS: 429,
    ErrorCode.LLM_NOT_CONFIGURED: 409,
    ErrorCode.UNAUTHORIZED: 401,
}
MAX_FIELD_ERRORS = 20


def _response(status: int, code: str, message: str, details: dict[str, object]) -> JSONResponse:
    body = ErrorView(
        error=ErrorBody.model_validate({"code": code, "message": message, "details": details})
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=status)


async def _agent_error(_: Request, exc: AgentError) -> JSONResponse:
    return _response(STATUS[exc.code], str(exc.code), exc.message, exc.details)


async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Без самих значений: в тексте задачи могут быть личные данные.
    errors = [
        {"field": ".".join(str(p) for p in e.get("loc", ())), "message": str(e.get("msg", ""))}
        for e in exc.errors()[:MAX_FIELD_ERRORS]
    ]
    return _response(422, "validation_error", "Request validation failed", {"errors": errors})


async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    return _response(exc.status_code, code, str(exc.detail), {})


async def _unhandled(_: Request, __: Exception) -> JSONResponse:
    return _response(500, "internal_error", "Internal error", {})


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AgentError, _agent_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled)
