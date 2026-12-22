from __future__ import annotations

import re
from collections.abc import Awaitable, Mapping
from typing import Final
from urllib.parse import quote

from aff.gateway.domain.connectors import ExecutionOutcome, ExecutionResult
from aff.gateway.domain.errors import ConnectorUnavailableError, UpstreamError
from aff.gateway.infrastructure.connectors.http import (
    ConnectorHttpClient,
    UpstreamIndeterminateError,
    UpstreamResponse,
    UpstreamUnavailableError,
)
from aff.shared.jsontypes import JsonObject, JsonValue

IDEMPOTENCY_HEADER: Final = "Idempotency-Key"
COMPENSATION_HEADER: Final = "X-Compensation"
UNAVAILABLE: Final = "connector_unavailable"
INDETERMINATE: Final = "upstream_indeterminate"
INVALID_PATH_VALUE: Final = "invalid_path_value"

# Upstream отказал самому шлюзу: симуляция ничего не говорит о действии.
GATEWAY_REJECTED: Final = frozenset({401, 403, 429})

_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_UNSAFE_SEGMENT_RE = re.compile(r"[/\\%?#\x00-\x1f\x7f]")


def segment(value: JsonValue) -> str:
    """Сегмент пути из параметра; точки кодируются, чтобы `..` не схлопнулось нормализацией."""
    return quote(str(value), safe="").replace(".", "%2E")


class UnsafePathValueError(UpstreamError):
    pass


def path_segment(value: JsonValue) -> str:
    """Кодируется и вдобавок ограничивается: прокси перед реальным API может
    декодировать `%2F` или `..`."""
    text = str(value)
    if _UNSAFE_SEGMENT_RE.search(text) or text in {".", ".."}:
        raise UnsafePathValueError(f"value {text!r} cannot be used in a URL path")
    return segment(text)


def fill_path(template: str, params: JsonObject) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: path_segment(params[m.group(1)]), template)


def as_object(value: JsonValue) -> JsonObject:
    return value if isinstance(value, Mapping) else {}


async def send_write(
    client: ConnectorHttpClient,
    method: str,
    path: str,
    body: JsonValue | None,
    idempotency_key: str,
) -> UpstreamResponse | ExecutionResult:
    """2xx-ответ; иначе исход: недоступен или 4xx — failed, 5xx или неизвестно — unknown."""
    try:
        response = await client.request(
            method, path, json_body=body, headers={IDEMPOTENCY_HEADER: idempotency_key}
        )
    except UpstreamUnavailableError:
        return ExecutionResult(ExecutionOutcome.FAILED, error=UNAVAILABLE)
    except UpstreamIndeterminateError:
        return ExecutionResult(ExecutionOutcome.UNKNOWN, error=INDETERMINATE)
    if response.status >= 500:
        return ExecutionResult(ExecutionOutcome.UNKNOWN, error=response.error_code)
    if not response.ok:
        return ExecutionResult(ExecutionOutcome.FAILED, error=response.error_code)
    return response


async def send_compensation(
    client: ConnectorHttpClient,
    method: str,
    path: str,
    body: JsonValue | None,
    idempotency_key: str,
) -> str | None:
    """Текст ошибки или None, если upstream принял компенсацию."""
    try:
        response = await client.request(
            method,
            path,
            json_body=body,
            headers={
                IDEMPOTENCY_HEADER: f"{idempotency_key}:compensate",
                COMPENSATION_HEADER: "true",
            },
        )
    except (UpstreamUnavailableError, UpstreamIndeterminateError) as exc:
        return str(exc) or type(exc).__name__
    return None if response.ok else response.error_code


async def state_or_empty(read: Awaitable[JsonObject]) -> JsonObject:
    """Снимок вокруг компенсации: неудачное чтение не должно мешать самому откату."""
    try:
        return await read
    except (ConnectorUnavailableError, UpstreamError):
        return {}


async def check_health(client: ConnectorHttpClient) -> bool:
    try:
        response = await client.request("GET", "/health")
    except (UpstreamUnavailableError, UpstreamIndeterminateError):
        return False
    return response.ok
