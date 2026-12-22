from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from aff.gateway.domain.connectors import SecurityEvent
from aff.gateway.domain.errors import ConnectorUnavailableError, UpstreamError
from aff.gateway.infrastructure.connectors.common import as_object
from aff.gateway.infrastructure.connectors.http import (
    ConnectorHttpClient,
    UpstreamIndeterminateError,
    UpstreamResponse,
    UpstreamUnavailableError,
)
from aff.shared.jsontypes import JsonValue

SECURITY_PAGE = 100


class MockSystemClient:
    """Системные маршруты демо-моков (`/_security-events`, `/_chaos`, `/_reset`).

    У реальных API их нет, поэтому коннекторы открывают их, только если манифест объявляет
    `demo_controls` (или, для кодовых коннекторов, если те написаны под мок).
    """

    def __init__(self, connector: str, client: ConnectorHttpClient) -> None:
        self._connector = connector
        self._client = client

    async def fetch_security_events(self, after_id: str | None) -> Sequence[SecurityEvent]:
        query = {"limit": str(SECURITY_PAGE)}
        if after_id:
            query["after_id"] = after_id
        response = await self._call("GET", "/_security-events", params=query)
        items = response.body.get("items")
        if not isinstance(items, list):
            raise UpstreamError(f"{self._connector} security events: malformed response")
        try:
            start = int(after_id) if after_id else 0
            # Сначала id: старый битый элемент у системы, не учитывающей after_id, не должен
            # навсегда останавливать синхронизацию.
            fresh = sorted((item for item in items if _event_id(item) > start), key=_event_id)[
                :SECURITY_PAGE
            ]
            return tuple(self._event(item) for item in fresh)
        except (KeyError, TypeError, ValueError) as exc:
            raise UpstreamError(f"{self._connector} security events: malformed item") from exc

    async def set_chaos(self, mode: str) -> None:
        await self._call("POST", "/_chaos", json_body={"mode": mode})

    async def chaos_mode(self) -> str:
        mode = (await self._call("GET", "/_chaos")).body.get("mode")
        if not isinstance(mode, str):
            raise UpstreamError(f"{self._connector} chaos: malformed response")
        return mode

    async def reset(self) -> None:
        await self._call("POST", "/_reset")

    def _event(self, item: JsonValue) -> SecurityEvent:
        data = as_object(item)
        client = data.get("client")
        return SecurityEvent(
            id=str(_event_id(item)),
            connector=self._connector,
            occurred_at=datetime.fromisoformat(str(data["ts"])),
            reason=str(data["reason"]),
            method=str(data["method"]),
            path=str(data["path"]),
            client=client if isinstance(client, str) else None,
        )

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json_body: JsonValue | None = None,
        params: Mapping[str, str] | None = None,
    ) -> UpstreamResponse:
        try:
            response = await self._client.request(method, path, json_body=json_body, params=params)
        except UpstreamUnavailableError as exc:
            raise ConnectorUnavailableError(f"{self._connector}: {exc}") from exc
        except UpstreamIndeterminateError as exc:
            raise UpstreamError(f"{self._connector}: {exc}") from exc
        if not response.ok:
            raise UpstreamError(f"{self._connector} {method} {path}: {response.error_code}")
        return response


def _event_id(item: JsonValue) -> int:
    raw = str(as_object(item)["id"])
    if not (raw.isascii() and raw.isdigit()):
        raise ValueError(f"event id {raw[:20]!r} is not a number")
    return int(raw)
