from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx2

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_permissions import error_code

BIG = {**TRANSFER, "amount": "2000.00"}


async def pending(gateway: Gateway) -> dict[str, Any]:
    body = (await gateway.preview("bank.transfer", BIG)).json()
    assert body["intent"]["status"] == "pending_approval"
    return await shown(gateway, body["intent"]["id"])


async def shown(gateway: Gateway, intent_id: str) -> dict[str, Any]:
    response = await gateway.operator.get(f"/admin/intents/{intent_id}")
    intent: dict[str, Any] = response.json()["intent"]
    return intent


async def approve(gateway: Gateway, intent_id: str, **body: Any) -> httpx2.Response:
    return await gateway.operator.post(f"/admin/intents/{intent_id}/approve", json=body or None)


def balance(intent: dict[str, Any]) -> Decimal:
    (item,) = [d for d in intent["preview"]["effects"]["diff"] if d["path"] == "ACC-1001.balance"]
    return Decimal(item["before"])


async def move_money(gateway: Gateway, amount: str) -> None:
    async with gateway.admin(gateway.bank) as admin:
        moved = await admin.post(
            "/transfers",
            json={"from_account": "ACC-1001", "to_account": "ACC-1003", "amount": amount},
            headers={"Idempotency-Key": f"outside-{amount}"},
        )
    assert moved.is_success, moved.text


async def test_state_changed_after_the_card_was_shown(gateway: Gateway) -> None:
    old = await pending(gateway)
    await move_money(gateway, "500.00")

    refused = await approve(gateway, old["id"], preview_version=old["preview"]["version"])

    assert (refused.status_code, error_code(refused)) == (409, "preview_changed")
    details = refused.json()["error"]["details"]
    assert "before.ACC-1001.balance" in details["changed"]
    assert details["would_succeed"] is True
    fresh = await shown(gateway, old["id"])
    assert fresh["status"] == "pending_approval"
    assert fresh["preview"]["version"] != old["preview"]["version"]
    assert balance(fresh) == balance(old) - 500
    assert fresh["expires_at"] == old["expires_at"]
    assert gateway.notifier.pending == [old["id"], old["id"]]

    approved = await approve(gateway, old["id"], preview_version=fresh["preview"]["version"])
    assert approved.status_code == 200, approved.text


async def test_stale_screen_cannot_approve(gateway: Gateway) -> None:
    old = await pending(gateway)
    await move_money(gateway, "500.00")
    assert (await approve(gateway, old["id"])).status_code == 409

    stale = await approve(gateway, old["id"], preview_version=old["preview"]["version"])

    assert error_code(stale) == "preview_changed"
    assert (await approve(gateway, old["id"])).status_code == 200


async def test_transfer_that_would_now_fail(gateway: Gateway) -> None:
    old = await pending(gateway)
    await move_money(gateway, "4000.00")

    refused = await approve(gateway, old["id"])

    assert (refused.status_code, error_code(refused)) == (409, "preview_changed")
    details = refused.json()["error"]["details"]
    assert (details["would_succeed"], details["error"]) == (False, "daily_limit_exceeded")
    assert (await shown(gateway, old["id"]))["status"] == "pending_approval"


async def test_unavailable_target(gateway: Gateway) -> None:
    old = await pending(gateway)
    gateway.plugs["bank"].connected = False

    refused = await approve(gateway, old["id"])

    assert error_code(refused) == "connector_unavailable"
    assert (await shown(gateway, old["id"]))["status"] == "pending_approval"
    gateway.plugs["bank"].connected = True
    assert (await approve(gateway, old["id"])).status_code == 200


async def test_two_operators_approve_once(gateway: Gateway) -> None:
    intent_id = (await pending(gateway))["id"]

    responses = await asyncio.gather(*(approve(gateway, intent_id) for _ in range(3)))

    assert sorted(r.status_code for r in responses) == [200, 409, 409]
    events = await gateway.events(intent_id)
    assert (events.count("approval_granted"), events.count("token_issued")) == (1, 1)


async def test_agent_does_not_see_the_version(gateway: Gateway) -> None:
    operator_view = await pending(gateway)
    agent_view = (await gateway.client.get(f"/v1/intents/{operator_view['id']}")).json()["intent"]
    assert operator_view["preview"]["version"]
    assert agent_view["preview"]["version"] is None


async def test_malformed_version_is_rejected(gateway: Gateway) -> None:
    intent_id = (await pending(gateway))["id"]
    for body in ({"preview_version": "latest"}, {"version": "0" * 16}):
        response = await approve(gateway, intent_id, **body)
        assert (response.status_code, error_code(response)) == (422, "validation_error")
    assert (await shown(gateway, intent_id))["status"] == "pending_approval"
