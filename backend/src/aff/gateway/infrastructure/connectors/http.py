from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

import httpx2

from aff.shared.jsontypes import JsonObject, JsonValue

DEFAULT_TIMEOUT_SECONDS = 5.0
_ERROR_CODE = re.compile(r"[a-z0-9_]{1,64}")


class UpstreamUnavailableError(Exception):
    """Запрос точно не обработан (соединение не установлено)."""


class UpstreamIndeterminateError(Exception):
    """Запрос мог быть обработан, а мог и нет (таймаут, обрыв соединения посреди запроса)."""


@dataclass(frozen=True, slots=True)
class UpstreamResponse:
    status: int
    body: JsonObject = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def error_code(self) -> str:
        error = self.body.get("error")
        code = safe_code(error.get("code")) if isinstance(error, Mapping) else None
        return code or f"http_{self.status}"


def safe_code(value: object) -> str | None:
    """Код цели уходит агенту и в неочищаемый журнал: только короткий идентификатор."""
    if isinstance(value, str) and _ERROR_CODE.fullmatch(value):
        return value
    return None


def to_wire(value: JsonValue) -> object:
    """Decimal -> строка, чтобы суммы уходили ровно с двумя знаками."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Mapping):
        return {k: to_wire(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_wire(v) for v in value]
    return value


class ConnectorHttpClient:
    """Клиент httpx2 с жёстким дедлайном, который действует и на in-process ASGI-транспорты."""

    def __init__(
        self,
        base_url: str,
        auth: httpx2.Auth,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._client = httpx2.AsyncClient(
            base_url=base_url, auth=auth, timeout=timeout_seconds, transport=transport
        )

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: JsonValue | None = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> UpstreamResponse:
        try:
            async with asyncio.timeout(self._timeout):
                response = await self._client.request(
                    method,
                    path,
                    json=to_wire(json_body) if json_body is not None else None,
                    params=dict(params) if params else None,
                    headers=dict(headers) if headers else None,
                )
        except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout) as exc:
            raise UpstreamUnavailableError(str(exc) or "connection failed") from exc
        except (TimeoutError, httpx2.TimeoutException) as exc:
            raise UpstreamIndeterminateError("request timed out") from exc
        # Ошибки чтения, недекодируемое тело и т. п.: запрос мог уже быть обработан.
        except httpx2.HTTPError as exc:
            raise UpstreamIndeterminateError(str(exc) or type(exc).__name__) from exc
        return UpstreamResponse(response.status_code, _json_object(response))

    async def aclose(self) -> None:
        await self._client.aclose()


def _json_object(response: httpx2.Response) -> JsonObject:
    try:
        data = response.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {"data": data}
