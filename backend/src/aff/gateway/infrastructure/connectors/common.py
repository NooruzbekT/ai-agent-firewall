from __future__ import annotations

import re
from collections.abc import Awaitable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Final
from urllib.parse import quote

from aff.gateway.domain.connectors import (
    CONNECTOR_UNAVAILABLE,
    STATE_UNVERIFIED,
    CompensationResult,
    ExecutionOutcome,
    ExecutionResult,
)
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
UNAVAILABLE: Final = CONNECTOR_UNAVAILABLE
INDETERMINATE: Final = "upstream_indeterminate"

# Цель отказала самому шлюзу: о действии такой ответ ничего не говорит.
GATEWAY_REJECTED: Final = frozenset({401, 403, 429})
# 409 с этим кодом: запрос с тем же ключом идемпотентности ещё исполняется.
KEY_IN_USE: Final = "idempotency_key_in_use"

_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_UNSAFE_SEGMENT_RE = re.compile(r"[/\\%?#\x00-\x1f\x7f]")


def segment(value: JsonValue) -> str:
    """Сегмент пути из параметра; точки кодируются, чтобы `..` не схлопнулось нормализацией."""
    return quote(str(value), safe="").replace(".", "%2E")


class UnsafePathValueError(UpstreamError):
    pass


def path_segment(value: JsonValue) -> str:
    """Опасное значение отклоняется, а не только кодируется: прокси перед реальным API может
    декодировать `%2F` или `..`."""
    text = str(value)
    if _UNSAFE_SEGMENT_RE.search(text) or text in {".", ".."}:
        raise UnsafePathValueError(f"value {text!r} cannot be used in a URL path")
    return segment(text)


def fill_path(template: str, params: JsonObject) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: path_segment(params[m.group(1)]), template)


def as_object(value: JsonValue) -> JsonObject:
    return value if isinstance(value, Mapping) else {}


def decimal_of(value: JsonValue) -> Decimal | None:
    """Число из ответа цели, записанное числом или строкой; None — не число."""
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def same_amount(left: JsonValue, right: JsonValue) -> bool:
    number = decimal_of(left)
    return number is not None and number == decimal_of(right)


async def send_write(
    client: ConnectorHttpClient,
    method: str,
    path: str,
    body: JsonValue | None,
    idempotency_key: str,
) -> UpstreamResponse | ExecutionResult:
    """2xx-ответ; иначе исход: недоступен или 4xx — failed (отказ шлюзу — с `refused`),
    5xx или неизвестно — unknown."""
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
        refused = response.status in GATEWAY_REJECTED or (
            response.status == 409 and response.error_code == KEY_IN_USE
        )
        return ExecutionResult(ExecutionOutcome.FAILED, error=response.error_code, refused=refused)
    return response


async def send_compensation(
    client: ConnectorHttpClient,
    method: str,
    path: str,
    body: JsonValue | None,
    idempotency_key: str,
) -> str | None:
    """Код ошибки; None — цель приняла компенсацию."""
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
    except UpstreamUnavailableError:
        return UNAVAILABLE
    except UpstreamIndeterminateError:
        return INDETERMINATE
    return None if response.ok else response.error_code


async def state_or_empty(read: Awaitable[JsonObject]) -> JsonObject:
    """Снимок вокруг компенсации: неудачное чтение не должно мешать самому откату."""
    try:
        return await read
    except (ConnectorUnavailableError, UpstreamError):
        return {}


async def state_or_refusal(read: Awaitable[JsonObject]) -> JsonObject | CompensationResult:
    """Снимок для условной компенсации: не прочитав текущее значение, откат не отправляется."""
    try:
        return await read
    except ConnectorUnavailableError:
        return CompensationResult(succeeded=False, error=UNAVAILABLE)
    except UpstreamError:
        return CompensationResult(succeeded=False, error=STATE_UNVERIFIED)


async def check_health(client: ConnectorHttpClient) -> bool:
    try:
        response = await client.request("GET", "/health")
    except (UpstreamUnavailableError, UpstreamIndeterminateError):
        return False
    return response.ok
