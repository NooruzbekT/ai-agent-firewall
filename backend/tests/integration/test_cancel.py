from __future__ import annotations

from typing import Any

from tests.integration.conftest import TRANSFER, Gateway

LARGE: dict[str, Any] = {**TRANSFER, "amount": "2500.00"}


async def _cancel(gateway: Gateway, intent_id: str) -> Any:
    return await gateway.client.post(f"/v1/intents/{intent_id}/cancel")


async def test_agent_withdraws_pending_intent(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"]

    response = await _cancel(gateway, intent_id)

    assert response.status_code == 200
    assert response.json()["intent"]["status"] == "cancelled"
    assert response.json()["token"] is None
    assert gateway.notifier.decided == [intent_id]
    events = await gateway.events(intent_id)
    assert "intent_cancelled" in events
    pending = await gateway.operator.get("/admin/intents", params={"status": "pending_approval"})
    assert pending.json()["items"] == []
    approve = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert approve.status_code == 409


async def test_cancelled_approved_intent_token_is_dead(gateway: Gateway) -> None:
    preview = (await gateway.preview("bank.transfer", TRANSFER)).json()
    intent_id, token = preview["intent"]["id"], preview["token"]

    response = await _cancel(gateway, intent_id)
    attempt = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.json()["intent"]["status"] == "cancelled"
    assert attempt.status_code == 409
    assert attempt.json()["error"]["code"] == "token_revoked"
    assert gateway.notifier.decided == []
    events = {str(r.event.event): r.event.data for r in await gateway.audit()}
    jti = events["token_issued"]["jti"]
    assert jti
    assert events["intent_cancelled"] == {"previous_status": "approved", "jti": jti}
    assert "operation_started" not in await gateway.events(intent_id)


async def test_withdrawn_requests_still_count_against_the_cap(gateway: Gateway) -> None:
    ids = [
        (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"] for _ in range(20)
    ]
    await _cancel(gateway, ids[0])

    blocked = await gateway.preview("bank.transfer", LARGE)
    gateway.clock.advance(601)
    later = await gateway.preview("bank.transfer", LARGE)

    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "too_many_pending"
    assert later.json()["intent"]["status"] == "pending_approval"


async def test_human_approved_intent_card_is_updated(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"]
    await gateway.operator.post(f"/admin/intents/{intent_id}/approve")

    await _cancel(gateway, intent_id)

    assert gateway.notifier.decided == [intent_id, intent_id]


async def test_only_unexecuted_intents_can_be_cancelled(gateway: Gateway) -> None:
    preview = (await gateway.preview("bank.transfer", TRANSFER)).json()
    intent_id = preview["intent"]["id"]
    await gateway.execute(intent_id, preview["token"], "bank.transfer", TRANSFER)
    denied = (await gateway.preview("bank.close_account", {"account": "ACC-1003"})).json()

    executed = await _cancel(gateway, intent_id)
    refused = await _cancel(gateway, denied["intent"]["id"])

    assert executed.status_code == 409
    assert executed.json()["error"]["code"] == "invalid_state"
    assert executed.json()["error"]["details"] == {"intent_id": intent_id, "status": "executed"}
    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == {
        "intent_id": denied["intent"]["id"],
        "status": "denied",
    }
    outcomes = [
        r.event.data["outcome"]
        for r in await gateway.audit()
        if r.event.event == "agent_request" and r.event.data["endpoint"] == "cancel"
    ]
    assert outcomes == ["invalid_state", "invalid_state"]


async def test_foreign_intent_is_not_found(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"]

    async with gateway.other_agent() as other:
        response = await other.post(f"/v1/intents/{intent_id}/cancel")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "intent_not_found"
    status = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["intent"]["status"]
    assert status == "pending_approval"


async def test_cancel_reason_is_kept_for_the_human(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"]

    response = await gateway.client.post(
        f"/v1/intents/{intent_id}/cancel", json={"reason": "  клиент \n  передумал "}
    )

    assert response.json()["intent"]["cancel_reason"] == "клиент передумал"
    admin = await gateway.operator.get(f"/admin/intents/{intent_id}")
    assert admin.json()["intent"]["cancel_reason"] == "клиент передумал"
    cancelled = [r.event for r in await gateway.audit() if r.event.event == "intent_cancelled"]
    assert "reason" not in cancelled[0].data


async def test_cancel_reason_with_invisible_characters_is_rejected(gateway: Gateway) -> None:
    intent_id = (await gateway.preview("bank.transfer", LARGE)).json()["intent"]["id"]

    response = await gateway.client.post(
        f"/v1/intents/{intent_id}/cancel", json={"reason": "ok\u202eevil"}
    )

    assert response.status_code == 422
    status = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["intent"]["status"]
    assert status == "pending_approval"
