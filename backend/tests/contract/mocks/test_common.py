from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from types import SimpleNamespace

import httpx2
import pytest

from aff.gateway.infrastructure.connectors.auth import BearerAuth, ChainAuth, HmacGatewaySignature
from aff.mocks.common import kit
from aff.mocks.common.chaos import COMPENSATION_HEADER
from aff.mocks.common.idempotency import IDEMPOTENCY_HEADER, REPLAYED_HEADER
from aff.mocks.common.kit import MAX_BODY_BYTES
from tests.support.mocks import SIGNING_SECRET, MockService, ServiceFactory, client_for


@dataclass(frozen=True, slots=True)
class Routes:
    read: str
    write_method: str
    write_path: str
    write_body: dict[str, object]
    other_body: dict[str, object]


ROUTES = {
    "bank": Routes(
        read="/accounts",
        write_method="POST",
        write_path="/transfers",
        write_body={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "10.00"},
        other_body={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "11.00"},
    ),
    "crm": Routes(
        read="/customers",
        write_method="PATCH",
        write_path="/customers/CUS-1001",
        write_body={"tier": "platinum"},
        other_body={"tier": "standard"},
    ),
}


@pytest.fixture(params=["bank", "crm"])
def service(request: pytest.FixtureRequest, make_service: ServiceFactory) -> MockService:
    return make_service(request.param)


@pytest.fixture
def routes(service: MockService) -> Routes:
    return ROUTES[service.name]


@pytest.fixture
async def client(service: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(service) as c:
        yield c


async def security_events(client: httpx2.AsyncClient) -> list[dict[str, object]]:
    response = await client.get("/_security-events")
    assert response.status_code == 200
    items: list[dict[str, object]] = response.json()["items"]
    return items


async def test_health_is_public(service: MockService) -> None:
    async with client_for(service, auth=False) as anon:
        response = await anon.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        (None, "missing_api_key"),
        ("Bearer wrong-key", "invalid_api_key"),
        ("Basic abc", "missing_api_key"),
        ("Bearer ", "missing_api_key"),
    ],
)
async def test_rejected_access_is_logged(
    service: MockService,
    client: httpx2.AsyncClient,
    routes: Routes,
    header: str | None,
    reason: str,
) -> None:
    headers = {"Authorization": header} if header else {}
    async with client_for(service, auth=False, headers=headers) as anon:
        response = await anon.get(routes.read, params={"probe": "1"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    events = await security_events(client)
    assert [(e["reason"], e["method"], e["path"]) for e in events] == [
        (reason, "GET", f"{routes.read}?probe=1")
    ]


@pytest.mark.parametrize(
    "body",
    [b"{not json", b'{"x": "' + b"a" * (MAX_BODY_BYTES + 1) + b'"}'],
    ids=["broken-json", "too-large"],
)
async def test_key_is_checked_before_the_body(
    service: MockService, client: httpx2.AsyncClient, routes: Routes, body: bytes
) -> None:
    headers = {"Content-Type": "application/json"}
    async with client_for(service, auth=False, headers=headers) as anon:
        response = await anon.request(routes.write_method, routes.write_path, content=body)

    assert response.status_code == 401
    events = await security_events(client)
    assert [(e["reason"], e["path"]) for e in events] == [("missing_api_key", routes.write_path)]


async def test_body_errors_with_valid_key_are_not_security_events(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    response = await client.request(
        routes.write_method,
        routes.write_path,
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert await security_events(client) == []


async def test_body_limit_still_applies_with_valid_key(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    body = b'{"x": "' + b"a" * (MAX_BODY_BYTES + 1) + b'"}'
    headers = {"Content-Type": "application/json"}
    for method, path in ((routes.write_method, routes.write_path), ("POST", "/_chaos")):
        response = await client.request(method, path, content=body, headers=headers)
        assert response.status_code == 413, path


async def test_system_routes_need_auth(service: MockService) -> None:
    async with client_for(service, auth=False) as anon:
        for method, path in (
            ("GET", "/_security-events"),
            ("GET", "/_chaos"),
            ("POST", "/_reset"),
        ):
            assert (await anon.request(method, path)).status_code == 401


async def test_security_events_paginate(service: MockService, client: httpx2.AsyncClient) -> None:
    async with client_for(service, auth=False) as anon:
        for _ in range(3):
            await anon.get("/_chaos")
    first = (await client.get("/_security-events", params={"limit": 2})).json()["items"]
    rest = (await client.get("/_security-events", params={"after_id": first[-1]["id"]})).json()[
        "items"
    ]
    assert len(first) == 2
    assert len(rest) == 1
    assert int(rest[0]["id"]) > int(first[-1]["id"])


async def test_error_500_chaos_fails_business_routes_only(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    assert (await client.post("/_chaos", json={"mode": "error_500"})).status_code == 200

    response = await client.get(routes.read)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "chaos_error"
    assert (await client.get("/_chaos")).json() == {"mode": "error_500"}


async def test_unknown_chaos_mode_is_rejected(client: httpx2.AsyncClient) -> None:
    response = await client.post("/_chaos", json={"mode": "explode"})
    assert response.status_code == 422


async def test_reset_restores_seed_and_chaos(client: httpx2.AsyncClient, routes: Routes) -> None:
    seeded = (await client.get(routes.read)).json()
    await client.request(routes.write_method, routes.write_path, json=routes.write_body)
    await client.post("/_chaos", json={"mode": "slow"})

    assert (await client.post("/_reset")).json() == {"status": "reset"}
    assert (await client.get("/_chaos")).json() == {"mode": "none"}
    assert (await client.get(routes.read)).json() == seeded


async def test_fail_compensation_hits_only_compensating_requests(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    await client.post("/_chaos", json={"mode": "fail_compensation"})

    normal = await client.request(routes.write_method, routes.write_path, json=routes.write_body)
    compensation = await client.request(
        routes.write_method,
        routes.write_path,
        json=routes.other_body,
        headers={COMPENSATION_HEADER: "true"},
    )
    assert normal.is_success
    assert compensation.status_code == 500


@pytest.mark.parametrize(
    ("mode", "delay_attr"), [("timeout", "timeout_delay_seconds"), ("slow", "slow_delay_seconds")]
)
async def test_delay_modes_still_process_the_request(
    service: MockService, client: httpx2.AsyncClient, routes: Routes, mode: str, delay_attr: str
) -> None:
    await client.post("/_chaos", json={"mode": mode})
    start = time.perf_counter()
    response = await client.get(routes.read)
    assert response.status_code == 200
    assert time.perf_counter() - start >= getattr(service.settings, delay_attr)


async def test_timeout_processes_request_even_if_client_gives_up(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    await client.post("/_chaos", json={"mode": "timeout"})
    headers = {IDEMPOTENCY_HEADER: "key-1"}
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.1):
            await client.request(
                routes.write_method, routes.write_path, json=routes.write_body, headers=headers
            )
    await client.post("/_chaos", json={"mode": "none"})

    replay = await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    assert replay.is_success
    assert replay.headers.get(REPLAYED_HEADER) == "true"


async def test_reset_keeps_used_nonces(make_service: ServiceFactory) -> None:
    service = make_service("bank", require_signature=True)
    signer = HmacGatewaySignature(SIGNING_SECRET, nonce=lambda: "fixed-nonce", service="bank")
    async with httpx2.AsyncClient(
        transport=service.transport(),
        base_url=service.base_url,
        auth=ChainAuth(BearerAuth(service.api_key), signer),
    ) as client:
        assert (await client.post("/_reset")).status_code == 200
        assert (await client.post("/_reset")).status_code == 403


async def test_idempotent_replay(client: httpx2.AsyncClient, routes: Routes) -> None:
    headers = {IDEMPOTENCY_HEADER: "key-1"}
    first = await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    second = await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    assert first.is_success
    assert second.status_code == first.status_code
    assert second.json() == first.json()
    assert second.headers.get(REPLAYED_HEADER) == "true"
    assert REPLAYED_HEADER not in first.headers


async def test_idempotency_key_reuse_with_other_request(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    headers = {IDEMPOTENCY_HEADER: "key-1"}
    await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    response = await client.request(
        routes.write_method, routes.write_path, json=routes.other_body, headers=headers
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "idempotency_key_reused"


async def test_failed_request_is_not_stored_under_key(
    client: httpx2.AsyncClient, routes: Routes
) -> None:
    headers = {IDEMPOTENCY_HEADER: "key-1"}
    await client.post("/_chaos", json={"mode": "error_500"})
    failed = await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    await client.post("/_chaos", json={"mode": "none"})
    retried = await client.request(
        routes.write_method, routes.write_path, json=routes.write_body, headers=headers
    )
    assert failed.status_code == 500
    assert retried.is_success
    assert REPLAYED_HEADER not in retried.headers


class TestSignature:
    @pytest.fixture
    def service(self, make_service: ServiceFactory) -> MockService:
        return make_service("bank", require_signature=True)

    @staticmethod
    def signed(
        service: MockService, *, nonce: str | None = None, clock: float | None = None
    ) -> httpx2.AsyncClient:
        signer = HmacGatewaySignature(
            SIGNING_SECRET,
            service=service.name,
            clock=(lambda: clock) if clock is not None else time.time,
            **({"nonce": lambda: nonce} if nonce else {}),
        )
        return httpx2.AsyncClient(
            transport=service.transport(),
            base_url=service.base_url,
            auth=ChainAuth(BearerAuth(service.api_key), signer),
        )

    async def test_signed_request_passes(self, service: MockService) -> None:
        async with self.signed(service) as client:
            assert (await client.get("/accounts")).status_code == 200
            response = await client.post(
                "/transfers",
                params={"dry_run": "true"},
                json={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "1.00"},
            )
            assert response.status_code == 200

    async def test_unsigned_request_is_rejected(
        self, service: MockService, client: httpx2.AsyncClient
    ) -> None:
        response = await client.get("/accounts")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "invalid_signature"
        async with self.signed(service) as signed:
            events = await security_events(signed)
        assert [e["reason"] for e in events] == ["missing_signature"]

    async def test_replayed_nonce_is_rejected(self, service: MockService) -> None:
        async with self.signed(service, nonce="fixed-nonce") as client:
            assert (await client.get("/accounts")).status_code == 200
            assert (await client.get("/accounts")).status_code == 403
        async with self.signed(service) as signed:
            events = await security_events(signed)
        assert [e["reason"] for e in events] == ["replayed_nonce"]

    async def test_nonce_is_remembered_while_the_signature_is_valid(
        self, service: MockService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        now = time.time()
        window = service.settings.signature_window_seconds
        ahead = now + window - 1
        async with self.signed(service, nonce="fixed-nonce", clock=ahead) as client:
            monkeypatch.setattr(kit, "time", SimpleNamespace(time=lambda: now))
            assert (await client.get("/accounts")).status_code == 200
            monkeypatch.setattr(kit, "time", SimpleNamespace(time=lambda: ahead + window - 1))
            assert (await client.get("/accounts")).status_code == 403

    async def test_forged_request_does_not_spend_the_nonce(self, service: MockService) -> None:
        forger = HmacGatewaySignature("other-secret", service="bank", nonce=lambda: "fixed-nonce")
        async with httpx2.AsyncClient(
            transport=service.transport(),
            base_url=service.base_url,
            auth=ChainAuth(BearerAuth(service.api_key), forger),
        ) as client:
            assert (await client.get("/accounts")).status_code == 403
        async with self.signed(service, nonce="fixed-nonce") as client:
            assert (await client.get("/accounts")).status_code == 200

    @pytest.mark.parametrize("shift", [-120, 120])
    async def test_stale_timestamp_is_rejected(self, service: MockService, shift: int) -> None:
        async with self.signed(service, clock=time.time() + shift) as client:
            assert (await client.get("/accounts")).status_code == 403
        async with self.signed(service) as signed:
            events = await security_events(signed)
        assert [e["reason"] for e in events] == ["stale_signature"]

    async def test_query_is_covered_by_signature(self, service: MockService) -> None:
        body = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "1.00"}

        async def strip_dry_run(request: httpx2.Request) -> None:
            request.url = request.url.copy_remove_param("dry_run")

        async with self.signed(service) as client:
            client.event_hooks["request"] = [strip_dry_run]
            response = await client.post("/transfers", params={"dry_run": "true"}, json=body)
            assert response.status_code == 403
            balances = (await client.get("/accounts/ACC-1001")).json()["balance"]
        assert balances == "50000.00"

    async def test_tampered_body_is_rejected(self, service: MockService) -> None:
        auth = ChainAuth(
            BearerAuth(service.api_key), HmacGatewaySignature(SIGNING_SECRET, service="bank")
        )
        request = httpx2.Request(
            "POST",
            f"{service.base_url}/transfers",
            json={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "1.00"},
        )
        signed = next(auth.auth_flow(request))
        tampered = httpx2.Request(
            "POST",
            signed.url,
            headers={k: v for k, v in signed.headers.items() if k.lower() != "content-length"},
            json={"from_account": "ACC-1001", "to_account": "ACC-9999", "amount": "1.00"},
        )
        async with httpx2.AsyncClient(transport=service.transport()) as client:
            response = await client.send(tampered)
        assert response.status_code == 403


async def test_signature_is_bound_to_target_service(make_service: ServiceFactory) -> None:
    bank = make_service("bank", require_signature=True)
    crm = make_service("crm", require_signature=True)
    signer = HmacGatewaySignature(SIGNING_SECRET, service="bank")
    request = httpx2.Request("POST", f"{bank.base_url}/_reset")
    signed = next(ChainAuth(BearerAuth(bank.api_key), signer).auth_flow(request))
    signed.headers["Authorization"] = f"Bearer {crm.api_key}"
    async with httpx2.AsyncClient(transport=crm.transport()) as client:
        response = await client.send(signed)
    assert response.status_code == 403
