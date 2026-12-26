from __future__ import annotations

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_admin import pending
from tests.integration.test_permissions import approved_transfer

FREEZE = "rules: [{id: freeze, action: bank.transfer, effect: deny}]\n"


async def reason_of(gateway: Gateway, intent_id: str) -> tuple[str, str | None]:
    listed = (await gateway.operator.get("/admin/intents")).json()["items"]
    shown = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert next(i for i in listed if i["id"] == intent_id) == shown
    return shown["status"], shown["closed_reason"]


async def freeze(gateway: Gateway) -> None:
    gateway.policies_path.write_text(FREEZE, encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200


async def test_params_mismatch(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    await gateway.execute(intent_id, token, "bank.transfer", {**TRANSFER, "amount": "9"})
    assert await reason_of(gateway, intent_id) == ("invalidated", "params_mismatch")


async def test_revoked_by_the_operator(gateway: Gateway) -> None:
    intent_id, _ = await approved_transfer(gateway)
    revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")
    assert revoked.json()["intent"]["closed_reason"] == "revoked_by_admin"
    assert await reason_of(gateway, intent_id) == ("invalidated", "revoked_by_admin")


async def test_policy_changed_before_the_execution(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    await freeze(gateway)
    await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert await reason_of(gateway, intent_id) == ("invalidated", "policy_changed")


async def test_policy_changed_before_the_approval(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    await freeze(gateway)
    await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert await reason_of(gateway, intent_id) == ("invalidated", "policy_changed")


async def test_other_statuses_have_no_reason(gateway: Gateway) -> None:
    intent_id, _ = await approved_transfer(gateway)
    assert await reason_of(gateway, intent_id) == ("approved", None)
    await gateway.client.post(f"/v1/intents/{intent_id}/cancel")
    assert await reason_of(gateway, intent_id) == ("cancelled", None)
