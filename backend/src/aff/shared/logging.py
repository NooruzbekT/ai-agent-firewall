from __future__ import annotations

import logging
import sys
from collections.abc import Mapping, MutableMapping
from contextlib import AbstractContextManager
from typing import Any, cast

import structlog
from structlog.typing import FilteringBoundLogger, Processor

SENSITIVE_PARTS = ("token", "secret", "key", "password", "authorization", "cookie", "signature")
# Исключения из SENSITIVE_PARTS: срок и статус токена, ключ повтора.
NOT_SENSITIVE = frozenset({"token_expires_at", "idempotency_key", "token_status"})
REDACTED = "***"
UVICORN_LOGGERS = ("uvicorn", "uvicorn.access")


def is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    if normalized in NOT_SENSITIVE:
        return False
    return any(part in normalized for part in SENSITIVE_PARTS)


def _redact(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            k: REDACTED if isinstance(k, str) and is_sensitive_key(k) else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact(item) for item in value]
    return value


def redact_secrets(
    _logger: object, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key in list(event_dict):
        if key == "event":
            continue
        event_dict[key] = REDACTED if is_sensitive_key(key) else _redact(event_dict[key])
    return event_dict


def check_level(name: str) -> str:
    if name.upper() not in logging.getLevelNamesMapping():
        raise ValueError("must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
    return name


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    renderer: Processor = (
        structlog.processors.JSONRenderer() if json_output else structlog.dev.ConsoleRenderer()
    )
    processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_secrets,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    _route_uvicorn(processors, renderer)
    structlog.configure(
        processors=[*processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[level.upper()]
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def _route_uvicorn(processors: list[Processor], renderer: Processor) -> None:
    """Строки доступа и ошибки uvicorn — в том же виде и с теми же полями контекста."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=processors,
            processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
        )
    )
    for name in UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        # Пусто — uvicorn не запущен или строки доступа отключены флагом.
        if logger.handlers:
            logger.handlers = [handler]


def log_context(**fields: object) -> AbstractContextManager[None]:
    """Поля во всех строках лога внутри блока, включая вложенные вызовы и созданные задачи."""
    return structlog.contextvars.bound_contextvars(**fields)


def get_logger(name: str | None = None) -> FilteringBoundLogger:
    return cast(FilteringBoundLogger, structlog.get_logger(name))
