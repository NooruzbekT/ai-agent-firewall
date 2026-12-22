from __future__ import annotations

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_permissions import approved_transfer, error_code
from tests.integration.test_rollback import executed_transfer


async def test_revoked_token_cannot_execute(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    before = await gateway.mock_state(gateway.bank)

    revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["intent"]["status"] == "invalidated"
    record = [r for r in await gateway.audit() if r.event.event == "token_revoked"][-1]
    assert record.event.actor == "web:admin"
    assert record.event.request_id == revoked.headers["X-Request-Id"]
    assert record.event.data["reason"] == "revoked_by_admin"

    attempt = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert (attempt.status_code, error_code(attempt)) == (409, "token_revoked")
    assert await gateway.mock_state(gateway.bank) == before


async def test_revoke_needs_approved_intent(gateway: Gateway) -> None:
    pending = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})
    pending_id = pending.json()["intent"]["id"]
    executed = await executed_transfer(gateway)

    for intent_id in (pending_id, executed["intent_id"]):
        response = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")
        assert (response.status_code, error_code(response)) == (409, "invalid_state")
    missing = await gateway.operator.post("/admin/intents/int_missing/revoke")
    assert (missing.status_code, error_code(missing)) == (404, "intent_not_found")


async def test_revoke_after_human_approval_updates_the_card(gateway: Gateway) -> None:
    pending = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})
    intent_id = pending.json()["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).is_success
    gateway.notifier.decided.clear()

    revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")

    assert revoked.json()["intent"]["status"] == "invalidated"
    assert gateway.notifier.decided == [intent_id]


async def test_revoke_of_auto_approved_intent_sends_no_card(gateway: Gateway) -> None:
    intent_id, _ = await approved_transfer(gateway)

    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")).is_success
    assert gateway.notifier.decided == []
