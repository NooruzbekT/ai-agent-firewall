from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.routing import APIRoute

from aff.gateway.domain.entities.token import TokenClaims
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.gateway.infrastructure.security.hmac_token_signer import HmacTokenSigner
from aff.gateway.presentation.http.routers import agent_v1
from tests.integration.conftest import TRANSFER, Gateway

BIG_TRANSFER = {**TRANSFER, "amount": "2000.00"}


async def pending(gateway: Gateway) -> str:
    body = (await gateway.preview("bank.transfer", BIG_TRANSFER)).json()
    assert body["intent"]["status"] == "pending_approval"
    return str(body["intent"]["id"])


def trail(records: list[Any]) -> list[tuple[str, str | None]]:
    return [(str(r.event.event), r.event.data.get("outcome")) for r in records]


async def test_approved_execution_trail(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    approved = await gateway.operator.post(
        f"/admin/intents/{intent_id}/approve", headers={"X-Request-Id": "req-approve"}
    )
    assert approved.status_code == 200
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    executed = await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)
    assert executed.status_code == 200

    records = [r for r in await gateway.audit() if r.event.intent_id == intent_id]
    assert trail(records) == [
        ("agent_request", "pending_approval"),
        ("policy_evaluated", None),
        ("shadow_executed", None),
        ("approval_requested", None),
        ("approval_granted", None),
        ("token_issued", None),
        ("agent_request", "ok"),
        ("agent_request", "accepted"),
        ("operation_started", None),
        ("operation_executed", None),
    ]
    by_event = {str(r.event.event): r.event for r in records}
    async with gateway.container.uow(read_only=True) as uow:
        intent = await uow.intents.get(intent_id)
    assert intent is not None
    assert by_event["policy_evaluated"].data["params_hash"] == str(intent.params_hash)
    assert by_event["operation_started"].data["params_hash"] == str(intent.params_hash)
    assert by_event["approval_granted"].request_id == "req-approve"
    assert by_event["token_issued"].request_id == "req-approve"


async def test_preview_events_carry_the_request_id(gateway: Gateway) -> None:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": TRANSFER},
        headers={"X-Request-Id": "req-preview"},
    )
    assert response.status_code == 200

    records = await gateway.audit()

    assert [e for e, _ in trail(records)] == [
        "agent_request",
        "policy_evaluated",
        "shadow_executed",
        "token_issued",
    ]
    assert {r.event.request_id for r in records} == {"req-preview"}


async def test_rejection_trail(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    rejected = await gateway.operator.post(
        f"/admin/intents/{intent_id}/reject", headers={"X-Request-Id": "req-reject"}
    )
    assert rejected.status_code == 200

    records = [r for r in await gateway.audit() if r.event.intent_id == intent_id]
    assert [e for e, _ in trail(records)] == [
        "agent_request",
        "policy_evaluated",
        "shadow_executed",
        "approval_requested",
        "approval_rejected",
    ]
    assert records[-1].event.actor == "web:admin"
    assert records[-1].event.request_id == "req-reject"


async def test_admin_actions_carry_the_request_id(gateway: Gateway) -> None:
    headers = {"X-Request-Id": "req-admin"}
    assert (await gateway.operator.post("/admin/policies/reload", headers=headers)).is_success
    chaos = await gateway.operator.post("/admin/chaos/bank", json={"mode": "none"}, headers=headers)
    assert chaos.is_success
    assert (await gateway.operator.post("/admin/reset", headers=headers)).is_success

    records = await gateway.audit()
    assert [str(r.event.event) for r in records] == [
        "policy_reloaded",
        "chaos_changed",
        "demo_reset",
    ]
    assert {r.event.request_id for r in records} == {"req-admin"}


async def test_reset_keeps_gateway_history(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    before = await gateway.audit()

    assert (await gateway.operator.post("/admin/reset")).is_success

    after = await gateway.audit()
    assert after[: len(before)] == before
    shown = await gateway.operator.get(f"/admin/intents/{intent_id}")
    assert shown.json()["intent"]["status"] == "pending_approval"
    assert (await gateway.operator.get("/admin/audit/verify")).json()["valid"] is True


async def test_admin_filters_narrow_the_lists(gateway: Gateway) -> None:
    allowed = (await gateway.preview("bank.transfer", TRANSFER)).json()
    await gateway.execute(allowed["intent"]["id"], allowed["token"], "bank.transfer", TRANSFER)
    crm = (
        await gateway.preview("crm.update_customer", {"customer_id": "CUS-1002", "tier": "gold"})
    ).json()
    async with gateway.other_agent() as other:
        foreign = (
            await other.post(
                "/v1/intents/preview", json={"action": "bank.transfer", "params": TRANSFER}
            )
        ).json()

    async def ids(path: str, **params: str) -> list[str]:
        response = await gateway.operator.get(path, params=params)
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert await ids("/admin/intents", agent_id="other-agent") == [foreign["intent"]["id"]]
    assert await ids("/admin/intents", action="crm.update_customer") == [crm["intent"]["id"]]
    assert await ids("/admin/intents", status="executed") == [allowed["intent"]["id"]]

    (operation,) = await ids("/admin/operations")
    assert await ids("/admin/operations", status="executed") == [operation]
    assert await ids("/admin/operations", status="failed") == []
    assert await ids("/admin/operations", intent_id=crm["intent"]["id"]) == []
    assert await ids("/admin/operations", intent_id=allowed["intent"]["id"]) == [operation]

    foreign_audit = (
        await gateway.operator.get("/admin/audit", params={"agent_id": "other-agent"})
    ).json()["items"]
    assert foreign_audit
    assert {e["agent_id"] for e in foreign_audit} == {"other-agent"}


async def test_every_agent_route_needs_a_key(gateway: Gateway) -> None:
    gateway.client.headers.pop("X-Agent-Key")
    routes = [
        (
            method,
            route.path.replace("{intent_id}", "int_1")
            .replace("{operation_id}", "op_1")
            .replace("{connector}", "bank")
            .replace("{resource}", "accounts"),
        )
        for route in agent_v1.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    ]
    assert len(routes) == 8
    for method, path in routes:
        response = await gateway.client.request(method, path, json={})
        assert response.status_code == 401, (method, path)
        assert response.json()["error"]["code"] == "unauthorized"
    assert set(await gateway.events()) == {"auth_failed"}


async def test_signed_token_with_unknown_jti_is_rejected(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"]
    async with gateway.container.uow(read_only=True) as uow:
        intent = await uow.intents.get(intent_id)
    assert intent is not None
    now = int(time.time())
    secret = gateway.container.settings.token_secret.get_secret_value()
    forged = HmacTokenSigner(secret).sign(
        TokenClaims(
            jti="tok_forged",
            intent_id=intent_id,
            action="bank.transfer",
            params_hash=ParamsFingerprint(str(intent.params_hash)),
            iat=now,
            exp=now + 60,
        )
    )
    before = await gateway.mock_state(gateway.bank)

    response = await gateway.execute(intent_id, forged, "bank.transfer", TRANSFER)

    assert (response.status_code, response.json()["error"]["code"]) == (401, "token_invalid")
    assert await gateway.mock_state(gateway.bank) == before


@pytest.mark.parametrize("incoming", ["bad id with spaces", "x" * 65])
async def test_malformed_client_request_id_is_replaced(gateway: Gateway, incoming: str) -> None:
    response = await gateway.client.get("/v1/actions", headers={"X-Request-Id": incoming})
    assert response.headers["X-Request-Id"].startswith("req_")
    (record,) = await gateway.audit()
    assert record.event.request_id == response.headers["X-Request-Id"]


async def test_client_request_id_is_kept(gateway: Gateway) -> None:
    response = await gateway.client.get("/v1/actions", headers={"X-Request-Id": "trace-42"})
    assert response.headers["X-Request-Id"] == "trace-42"
    (record,) = await gateway.audit()
    assert record.event.request_id == "trace-42"
