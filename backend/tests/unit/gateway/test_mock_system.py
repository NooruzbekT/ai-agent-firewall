from __future__ import annotations

from typing import Any

import httpx2
import pytest

from aff.gateway.domain.errors import UpstreamError
from aff.gateway.infrastructure.connectors.auth import BearerAuth
from aff.gateway.infrastructure.connectors.http import ConnectorHttpClient
from aff.gateway.infrastructure.connectors.mock_system import SECURITY_PAGE, MockSystemClient


def item(event_id: object) -> dict[str, Any]:
    return {
        "id": event_id,
        "ts": "2026-12-22T10:00:00+00:00",
        "reason": "missing_api_key",
        "method": "GET",
        "path": "/accounts",
        "client": "10.0.0.1",
    }


def system(items: list[dict[str, Any]], seen: list[httpx2.Request]) -> MockSystemClient:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"items": items})

    client = ConnectorHttpClient(
        "http://bank-mock", BearerAuth("key"), transport=httpx2.MockTransport(handler)
    )
    return MockSystemClient("bank", client)


async def test_page_is_bounded_ordered_and_after_the_cursor() -> None:
    seen: list[httpx2.Request] = []
    flood = [item(n) for n in range(SECURITY_PAGE + 50, 0, -1)]

    events = await system(flood, seen).fetch_security_events("7")

    assert seen[0].url.params["limit"] == str(SECURITY_PAGE)
    assert seen[0].url.params["after_id"] == "7"
    # Система игнорирует after_id и limit: страница — ближайшие события после курсора.
    assert [int(e.id) for e in events] == list(range(8, 8 + SECURITY_PAGE))


@pytest.mark.parametrize(
    "event_id", ["None", "1e3", "-1", "١٢"], ids=["word", "exp", "neg", "arabic"]
)
async def test_non_numeric_id_is_rejected(event_id: str) -> None:
    with pytest.raises(UpstreamError, match="malformed item"):
        await system([item(event_id)], []).fetch_security_events(None)


async def test_old_broken_item_does_not_block_new_events() -> None:
    broken = {"id": 3, "reason": "missing_api_key"}

    events = await system([broken, item(9)], []).fetch_security_events("7")

    assert [e.id for e in events] == ["9"]
