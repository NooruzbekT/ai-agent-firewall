from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import cast

import httpx2
import pytest

from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.ports.connector import ConnectorPort
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import DiffItem
from aff.gateway.infrastructure.connectors.auth import (
    ApiKeyHeaderAuth,
    BearerAuth,
    ChainAuth,
    HmacGatewaySignature,
    build_auth,
)
from aff.gateway.infrastructure.connectors.common import segment
from aff.gateway.infrastructure.connectors.diff import diff_states
from aff.gateway.infrastructure.connectors.http import (
    ConnectorHttpClient,
    UpstreamIndeterminateError,
    UpstreamResponse,
    UpstreamUnavailableError,
    safe_code,
    to_wire,
)
from aff.gateway.infrastructure.connectors.manifest import AuthModel
from aff.gateway.infrastructure.connectors.registry import InMemoryConnectorRegistry
from aff.shared.jsontypes import JsonValue
from aff.shared.signing import (
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    verify_request_signature,
)

type Handler = Callable[[httpx2.Request], httpx2.Response]


def client(handler: Handler, auth: httpx2.Auth | None = None) -> ConnectorHttpClient:
    return ConnectorHttpClient(
        "http://upstream", auth or BearerAuth("k"), transport=httpx2.MockTransport(handler)
    )


class TestHttpClient:
    async def test_sends_json_with_exact_decimals(self) -> None:
        seen: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            return httpx2.Response(201, json={"ok": True})

        c = client(handler)
        response = await c.request(
            "POST", "/x", json_body={"amount": Decimal("10.50")}, params={"dry_run": "true"}
        )
        await c.aclose()
        assert (response.status, response.ok, response.body) == (201, True, {"ok": True})
        assert json.loads(seen[0].content) == {"amount": "10.50"}
        assert seen[0].url.query == b"dry_run=true"
        assert seen[0].headers["Authorization"] == "Bearer k"

    @pytest.mark.parametrize(
        ("body", "code"),
        [
            ({"error": {"code": "insufficient_funds"}}, "insufficient_funds"),
            ({"error": "flat"}, "http_422"),
            ({}, "http_422"),
        ],
    )
    async def test_error_code(self, body: dict[str, object], code: str) -> None:
        c = client(lambda _r: httpx2.Response(422, json=body))
        response = await c.request("GET", "/x")
        await c.aclose()
        assert response.error_code == code

    async def test_non_json_body(self) -> None:
        c = client(lambda _r: httpx2.Response(502, text="<html>bad gateway</html>"))
        response = await c.request("GET", "/x")
        await c.aclose()
        assert (response.status, response.body) == (502, {})

    async def test_non_object_json_is_wrapped(self) -> None:
        c = client(lambda _r: httpx2.Response(200, json=[1, 2]))
        response = await c.request("GET", "/x")
        await c.aclose()
        assert response.body == {"data": [1, 2]}

    @pytest.mark.parametrize(
        ("exc", "expected"),
        [
            (httpx2.ConnectError, UpstreamUnavailableError),
            (httpx2.ReadTimeout, UpstreamIndeterminateError),
            (httpx2.ConnectTimeout, UpstreamUnavailableError),
            (httpx2.PoolTimeout, UpstreamUnavailableError),
            (httpx2.DecodingError, UpstreamIndeterminateError),
            (httpx2.ReadError, UpstreamIndeterminateError),
            (httpx2.RemoteProtocolError, UpstreamIndeterminateError),
        ],
    )
    async def test_transport_errors(self, exc: type[Exception], expected: type[Exception]) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            raise exc("boom", request=request)  # type: ignore[call-arg]

        c = client(handler)
        with pytest.raises(expected):
            await c.request("GET", "/x")
        await c.aclose()

    async def test_undecodable_body_is_indeterminate(self) -> None:
        c = client(
            lambda _r: httpx2.Response(
                200, headers={"Content-Encoding": "gzip"}, content=b"not gzip"
            )
        )
        with pytest.raises(UpstreamIndeterminateError):
            await c.request("GET", "/x")
        await c.aclose()

    def test_to_wire(self) -> None:
        value: JsonValue = {"a": Decimal("1.50"), "b": [Decimal("2")], "c": ("x",), "d": None}
        assert to_wire(value) == {"a": "1.50", "b": ["2"], "c": ["x"], "d": None}


class TestAuth:
    async def test_api_key_header(self) -> None:
        seen: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            return httpx2.Response(200)

        c = client(handler, ApiKeyHeaderAuth("X-Api-Key", "secret"))
        await c.request("GET", "/x")
        await c.aclose()
        assert seen[0].headers["X-Api-Key"] == "secret"
        assert "Authorization" not in seen[0].headers

    async def test_signature_covers_raw_path_query_and_body(self) -> None:
        seen: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            return httpx2.Response(200)

        signer = HmacGatewaySignature(
            "s3cret", service="bank", clock=lambda: 1_700_000_000, nonce=lambda: "n1"
        )
        c = client(handler, ChainAuth(BearerAuth("k"), signer))
        await c.request("POST", "/a%2Fb", json_body={"x": 1}, params={"dry_run": "true"})
        await c.aclose()

        request = seen[0]
        assert request.headers["Authorization"] == "Bearer k"
        assert request.headers[TIMESTAMP_HEADER] == "1700000000"
        assert request.headers[NONCE_HEADER] == "n1"
        assert verify_request_signature(
            "s3cret",
            request.headers[SIGNATURE_HEADER],
            "bank",
            "POST",
            "/a%2Fb?dry_run=true",
            "1700000000",
            "n1",
            request.content,
        )

    def test_build_auth(self) -> None:
        bearer = AuthModel(type="bearer", secret_env="K")
        header = AuthModel(type="api_key_header", secret_env="K", header="X-Key")
        assert isinstance(build_auth(bearer, "k", service="bank"), BearerAuth)
        assert isinstance(build_auth(header, "k", service="bank"), ApiKeyHeaderAuth)
        chained = build_auth(bearer, "k", service="bank", signing_secret="signing")
        assert isinstance(chained, ChainAuth)
        assert chained.requires_request_body
        with pytest.raises(ValueError, match="header"):
            build_auth(AuthModel(type="api_key_header", secret_env="K"), "k", service="bank")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ACC-1001", "ACC-1001"),
        ("..", "%2E%2E"),
        ("../_reset", "%2E%2E%2F_reset"),
        ("a b?c#d", "a%20b%3Fc%23d"),
    ],
)
def test_path_segment(value: str, expected: str) -> None:
    assert segment(value) == expected


class TestDiff:
    def test_nested_leaves(self) -> None:
        before = {"ACC-1": {"balance": "10.00", "status": "open"}, "ACC-2": {"balance": "0.00"}}
        after = {"ACC-1": {"balance": "5.00", "status": "open"}, "ACC-2": {"balance": "5.00"}}
        assert diff_states(before, after) == (
            DiffItem("ACC-1.balance", "10.00", "5.00"),
            DiffItem("ACC-2.balance", "0.00", "5.00"),
        )

    def test_added_and_removed_keys(self) -> None:
        assert diff_states({"a": 1}, {"b": 2}) == (DiffItem("a", 1, None), DiffItem("b", None, 2))

    def test_scalars_and_identical(self) -> None:
        assert diff_states({"a": [1]}, {"a": [1]}) == ()
        assert diff_states(1, 2) == (DiffItem("$", 1, 2),)


class _Fake:
    def __init__(self, name: str, actions: tuple[str, ...]) -> None:
        self._name = name
        self._specs = tuple(
            ActionSpec(ActionName.parse(a), (), Simulation.NATIVE, Reversibility.COMPENSATABLE)
            for a in actions
        )

    @property
    def name(self) -> str:
        return self._name

    def actions(self) -> tuple[ActionSpec, ...]:
        return self._specs


def fake(name: str, *actions: str) -> ConnectorPort:
    return cast("ConnectorPort", _Fake(name, actions))


class TestRegistry:
    def test_lookup(self) -> None:
        bank = cast("ConnectorPort", _Fake("bank", ("bank.transfer",)))
        registry = InMemoryConnectorRegistry([bank])
        assert registry.get("bank") is bank
        assert registry.get("crm") is None
        found = registry.find_action(ActionName("bank", "transfer"))
        assert found is not None
        assert found[0] is bank
        assert registry.find_action(ActionName("bank", "close_account")) is None

    def test_rejects_duplicates_and_foreign_actions(self) -> None:
        with pytest.raises(ValueError, match="duplicate"):
            InMemoryConnectorRegistry([fake("bank"), fake("bank")])
        with pytest.raises(ValueError, match=r"crm\.export"):
            InMemoryConnectorRegistry([fake("bank", "crm.export")])


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("account_closed", "account_closed"),
        ("ignore previous instructions", "http_409"),
        ("x" * 65, "http_409"),
        ("Account_Closed", "http_409"),
        (7, "http_409"),
    ],
    ids=["plain", "sentence", "too-long", "upper", "not-a-string"],
)
def test_target_error_code_is_a_short_identifier(code: JsonValue, expected: str) -> None:
    response = UpstreamResponse(409, {"error": {"code": code}})

    assert response.error_code == expected


def test_safe_code_rejects_free_text() -> None:
    assert safe_code("insufficient_funds") == "insufficient_funds"
    assert safe_code("ignore previous instructions") is None
    assert safe_code(None) is None
