from __future__ import annotations

from typing import Any

import httpx2

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_permissions import approved_transfer, balance, error_code

CUSTOMER = "CUS-1001"
EXPORT: dict[str, Any] = {"destination": "s3://internal-reports", "fields": ["id", "name"]}


async def executed_transfer(gateway: Gateway) -> dict[str, Any]:
    intent_id, token = await approved_transfer(gateway)
    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert response.status_code == 200, response.text
    operation: dict[str, Any] = response.json()["operation"]
    assert operation["status"] == "executed"
    return operation


async def executed_after_approval(
    gateway: Gateway, action: str, params: dict[str, Any]
) -> dict[str, Any]:
    preview = await gateway.preview(action, params)
    assert preview.json()["intent"]["status"] == "pending_approval", preview.text
    intent_id = preview.json()["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).status_code == 200
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    response = await gateway.execute(intent_id, token, action, params)
    assert response.status_code == 200, response.text
    operation: dict[str, Any] = response.json()["operation"]
    return operation


async def rollback(gateway: Gateway, operation_id: str) -> httpx2.Response:
    return await gateway.client.post(f"/v1/operations/{operation_id}/rollback")


async def balances(gateway: Gateway) -> tuple[str, str]:
    return await balance(gateway, "ACC-1001"), await balance(gateway, "ACC-1002")


async def customer(gateway: Gateway) -> dict[str, Any]:
    async with gateway.admin(gateway.crm) as admin:
        response = await admin.get(f"/customers/{CUSTOMER}", params={"include_deleted": "true"})
    body: dict[str, Any] = response.json()
    return body


async def test_rollback_restores_balance(gateway: Gateway) -> None:
    initial = await balances(gateway)
    operation = await executed_transfer(gateway)
    assert await balances(gateway) != initial

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 200, response.text
    rolled_back = response.json()["operation"]
    assert rolled_back["status"] == "rolled_back"
    assert rolled_back["rolled_back_at"] is not None
    assert rolled_back["compensation"]["succeeded"] is True
    assert rolled_back["compensation"]["error"] is None
    assert await balances(gateway) == initial
    stored = await gateway.operator.get(
        "/admin/operations", params={"intent_id": operation["intent_id"]}
    )
    compensation = stored.json()["items"][0]["compensation"]
    assert compensation["before"] != compensation["after"]
    events = await gateway.events(operation["intent_id"])
    assert events[-3:] == ["agent_request", "rollback_requested", "rollback_completed"]
    intent = (await gateway.client.get(f"/v1/intents/{operation['intent_id']}")).json()["intent"]
    assert intent["status"] == "rolled_back"


async def test_crm_delete_restored_on_rollback(gateway: Gateway) -> None:
    operation = await executed_after_approval(
        gateway, "crm.delete_customer", {"customer_id": CUSTOMER}
    )
    assert (await customer(gateway))["deleted_at"] is not None

    response = await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback")

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "rolled_back"
    assert (await customer(gateway))["deleted_at"] is None
    requested = [r for r in await gateway.audit() if r.event.event == "rollback_requested"]
    assert requested[0].event.actor == "web:admin"
    assert requested[0].event.request_id == response.headers["X-Request-Id"]


async def test_double_rollback_rejected(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)
    assert (await rollback(gateway, operation["id"])).status_code == 200
    restored = await balances(gateway)

    again = await rollback(gateway, operation["id"])

    assert again.status_code == 409
    assert error_code(again) == "invalid_state"
    assert await balances(gateway) == restored


async def test_irreversible_rollback_rejected(gateway: Gateway) -> None:
    operation = await executed_after_approval(gateway, "crm.export_customers", EXPORT)

    for client in (gateway.client, gateway.operator):
        prefix = "/v1" if client is gateway.client else "/admin"
        response = await client.post(f"{prefix}/operations/{operation['id']}/rollback")
        assert response.status_code == 409
        assert error_code(response) == "irreversible"

    listed = await gateway.operator.get(
        "/admin/operations", params={"action": "crm.export_customers"}
    )
    assert listed.json()["items"][0]["status"] == "executed"
    assert "rollback_requested" not in await gateway.events(operation["intent_id"])


async def test_compensation_failure_reported_and_retryable(gateway: Gateway) -> None:
    initial = await balances(gateway)
    operation = await executed_transfer(gateway)
    await gateway.chaos(gateway.bank, "fail_compensation")

    failed = await rollback(gateway, operation["id"])

    assert failed.status_code == 502
    assert error_code(failed) == "upstream_error"
    details = failed.json()["error"]["details"]
    assert details["operation_id"] == operation["id"]
    stored = await gateway.operator.get(f"/admin/intents/{operation['intent_id']}")
    compensation = stored.json()["operation"]["compensation"]
    assert details["error"] == compensation["error"]
    assert compensation["succeeded"] is False
    assert gateway.notifier.alerts == ["Откат не выполнен"]
    assert "rollback_failed" in await gateway.events(operation["intent_id"])
    assert await balances(gateway) != initial

    await gateway.chaos(gateway.bank, "none")
    retried = await rollback(gateway, operation["id"])

    assert retried.status_code == 200, retried.text
    assert retried.json()["operation"]["status"] == "rolled_back"
    assert await balances(gateway) == initial


async def test_rollback_to_closed_account_fails_without_moving_money(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)
    async with gateway.admin(gateway.bank) as admin:
        assert (await admin.post("/accounts/ACC-1002/close")).status_code == 200
    after_transfer = await balances(gateway)

    failed = await rollback(gateway, operation["id"])

    assert failed.status_code == 502
    assert error_code(failed) == "upstream_error"
    assert "account_closed" in failed.json()["error"]["message"]
    assert gateway.notifier.alerts == ["Откат не выполнен"]
    assert await balances(gateway) == after_transfer
    listed = await gateway.operator.get(
        "/admin/operations", params={"intent_id": operation["intent_id"]}
    )
    stored = listed.json()["items"][0]
    assert stored["status"] == "rollback_failed"
    assert stored["compensation"]["error"] == "account_closed"


async def test_rollback_with_target_down_is_connector_unavailable(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)
    gateway.plugs["bank"].connected = False

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 502
    assert error_code(response) == "connector_unavailable"
    unavailable = [r for r in await gateway.audit() if r.event.event == "connector_unavailable"]
    assert unavailable[-1].event.data == {"connector": "bank", "stage": "rollback"}
    assert await stored_status(gateway, operation["intent_id"]) == "rollback_failed"
    assert gateway.notifier.alerts == ["Откат не выполнен"]


async def stored_status(gateway: Gateway, intent_id: str) -> str:
    listed = await gateway.operator.get("/admin/operations", params={"intent_id": intent_id})
    status: str = listed.json()["items"][0]["status"]
    return status


async def freeze(gateway: Gateway, action: str, extra: str = "") -> None:
    raw = gateway.policies_path.read_text(encoding="utf-8")
    scope = f", {extra}" if extra else ""
    rule = f"rules:\n  - {{id: freeze, action: {action}, effect: deny{scope}}}\n"
    gateway.policies_path.write_text(raw.replace("rules:\n", rule), encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200


async def test_denied_action_cannot_be_rolled_back_by_agent(gateway: Gateway) -> None:
    initial = await balances(gateway)
    operation = await executed_transfer(gateway)
    before = await balances(gateway)
    await freeze(gateway, "bank.transfer")

    response = await rollback(gateway, operation["id"])

    assert (response.status_code, error_code(response)) == (403, "intent_denied")
    assert response.json()["error"]["details"]["rules"] == ["freeze"]
    assert await balances(gateway) == before
    assert await stored_status(gateway, operation["intent_id"]) == "executed"
    rejected = [r for r in await gateway.audit() if r.event.event == "agent_request"][-1]
    assert rejected.event.data["outcome"] == "intent_denied"

    by_operator = await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback")
    assert by_operator.status_code == 200, by_operator.text
    assert await balances(gateway) == initial


async def test_denied_rollback_of_rolled_back_operation_is_invalid_state(
    gateway: Gateway,
) -> None:
    operation = await executed_transfer(gateway)
    assert (await rollback(gateway, operation["id"])).status_code == 200
    await freeze(gateway, "bank.transfer")

    response = await rollback(gateway, operation["id"])

    assert (response.status_code, error_code(response)) == (409, "invalid_state")


async def test_unreadable_state_blocks_conditional_rollback(gateway: Gateway) -> None:
    operation = await lowered_limit(gateway)
    await gateway.chaos(gateway.bank, "error_500")
    gateway.plugs["bank"].sent.clear()

    response = await rollback(gateway, operation["id"])

    assert gateway.plugs["bank"].sent == ["GET"]
    await gateway.chaos(gateway.bank, "none")
    assert (response.status_code, error_code(response)) == (502, "upstream_error")
    assert "state_unverified" in response.json()["error"]["message"]
    assert await daily_limit(gateway) == "1000.00"
    assert await stored_status(gateway, operation["intent_id"]) == "rollback_failed"


async def test_foreign_operation_is_not_found(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)

    async with gateway.other_agent() as other:
        response = await other.post(f"/v1/operations/{operation['id']}/rollback")

    assert response.status_code == 404
    assert error_code(response) == "operation_not_found"
    requests = [r for r in await gateway.audit() if r.event.agent_id == "other-agent"]
    assert requests[-1].event.data["outcome"] == "operation_not_found"
    assert await gateway.events(operation["intent_id"]) == [
        "agent_request",
        "policy_evaluated",
        "shadow_executed",
        "token_issued",
        "agent_request",
        "operation_started",
        "operation_executed",
    ]


async def test_failed_operation_cannot_be_rolled_back(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    gateway.plugs["bank"].connected = False
    failed = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    operation_id = failed.json()["error"]["details"]["operation_id"]
    gateway.plugs["bank"].connected = True

    response = await rollback(gateway, operation_id)

    assert response.status_code == 409
    assert error_code(response) == "invalid_state"


async def daily_limit(gateway: Gateway) -> str:
    async with gateway.admin(gateway.bank) as admin:
        value: str = (await admin.get("/accounts/ACC-1001")).json()["daily_limit"]
    return value


async def lowered_limit(gateway: Gateway) -> dict[str, Any]:
    params = {"account": "ACC-1001", "limit": "1000.00"}
    preview = await gateway.preview("bank.set_daily_limit", params)
    body = preview.json()
    assert body["intent"]["status"] == "approved", preview.text
    response = await gateway.execute(
        body["intent"]["id"], body["token"], "bank.set_daily_limit", params
    )
    assert response.status_code == 200, response.text
    operation: dict[str, Any] = response.json()["operation"]
    return operation


async def customer_tier(gateway: Gateway, customer_id: str = "CUS-1002") -> str:
    async with gateway.admin(gateway.crm) as admin:
        tier: str = (await admin.get(f"/customers/{customer_id}")).json()["tier"]
    return tier


async def upgraded_customer(gateway: Gateway) -> dict[str, Any]:
    params = {"customer_id": "CUS-1002", "tier": "gold"}
    preview = await gateway.preview("crm.update_customer", params)
    body = preview.json()
    assert body["intent"]["status"] == "approved", preview.text
    response = await gateway.execute(
        body["intent"]["id"], body["token"], "crm.update_customer", params
    )
    assert response.status_code == 200, response.text
    operation: dict[str, Any] = response.json()["operation"]
    return operation


async def test_limit_rollback_restores_previous_value(gateway: Gateway) -> None:
    initial = await daily_limit(gateway)
    operation = await lowered_limit(gateway)

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 200, response.text
    assert await daily_limit(gateway) == initial


async def test_rollback_keeps_change_made_after_the_operation(gateway: Gateway) -> None:
    operation = await lowered_limit(gateway)
    async with gateway.admin(gateway.bank) as admin:
        assert (await admin.put("/accounts/ACC-1001/limit", json={"limit": "3000.00"})).is_success

    for _ in range(2):
        response = await rollback(gateway, operation["id"])
        assert (response.status_code, error_code(response)) == (409, "state_changed")

    assert await daily_limit(gateway) == "3000.00"
    listed = await gateway.operator.get(
        "/admin/operations", params={"intent_id": operation["intent_id"]}
    )
    stored = listed.json()["items"][0]
    assert stored["status"] == "rollback_failed"
    assert stored["compensation"]["error"] == "state_changed"
    assert gateway.notifier.alerts == ["Откат не выполнен"]


async def test_unknown_operation_cannot_be_rolled_back(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    await gateway.chaos(gateway.bank, "error_500")
    unknown = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    operation_id = unknown.json()["operation"]["id"]
    await gateway.chaos(gateway.bank, "none")

    response = await rollback(gateway, operation_id)

    assert (response.status_code, error_code(response)) == (409, "invalid_state")
    rejected = [r for r in await gateway.audit() if r.event.event == "agent_request"][-1]
    assert rejected.event.intent_id == intent_id
    assert rejected.event.data == {
        "endpoint": "rollback",
        "outcome": "invalid_state",
        "operation_id": operation_id,
        "action": "bank.transfer",
    }


async def test_only_an_operator_undoes_what_a_human_approved(gateway: Gateway) -> None:
    params = {**TRANSFER, "amount": "2000.00"}
    initial = await balances(gateway)
    operation = await executed_after_approval(gateway, "bank.transfer", params)
    executed = await balances(gateway)

    refused = await rollback(gateway, operation["id"])

    assert (refused.status_code, error_code(refused)) == (403, "intent_denied")
    details = refused.json()["error"]["details"]
    assert details == {"operation_id": operation["id"], "rules": ["approval:human"]}
    refusals = [r.event for r in await gateway.audit() if r.event.data.get("rules")]
    assert [(e.event, e.data["rules"]) for e in refusals] == [("agent_request", ["approval:human"])]
    assert await balances(gateway) == executed
    by_operator = await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback")
    assert by_operator.status_code == 200, by_operator.text
    assert await balances(gateway) == initial


async def test_exhausted_limit_does_not_block_the_rollback(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)
    for _ in range(3):
        await approved_transfer(gateway, amount="1000.00")
    await approved_transfer(gateway, amount="750.00")

    assert (await rollback(gateway, operation["id"])).status_code == 200


async def test_admin_rollback_of_missing_operation(gateway: Gateway) -> None:
    response = await gateway.operator.post("/admin/operations/op_missing/rollback")

    assert (response.status_code, error_code(response)) == (404, "operation_not_found")


async def test_agent_rollback_hides_target_data(gateway: Gateway) -> None:
    async with gateway.admin(gateway.crm) as admin:
        email: str = (await admin.get("/customers/CUS-1002")).json()["email"]
    operation = await upgraded_customer(gateway)

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 200, response.text
    assert email not in response.text
    compensation = response.json()["operation"]["compensation"]
    assert compensation["succeeded"] is True
    assert compensation["before"]["CUS-1002"]["tier"] == "gold"
    by_operator = await gateway.operator.get(
        "/admin/operations", params={"intent_id": operation["intent_id"]}
    )
    assert email in by_operator.text


async def test_rollback_journal_keeps_paths_not_values(gateway: Gateway) -> None:
    async with gateway.admin(gateway.crm) as admin:
        email: str = (await admin.get("/customers/CUS-1002")).json()["email"]
    operation = await upgraded_customer(gateway)

    assert (await rollback(gateway, operation["id"])).status_code == 200

    (record,) = [r for r in await gateway.audit() if r.event.event == "rollback_completed"]
    changed = record.event.data["changed"]
    assert isinstance(changed, list)
    assert "CUS-1002.tier" in changed
    assert set(record.event.data) == {"changed"}
    assert email not in str(record.event.data)
    assert "gold" not in str(record.event.data)


async def test_agent_cannot_restore_limit_that_now_needs_approval(gateway: Gateway) -> None:
    async with gateway.admin(gateway.bank) as admin:
        assert (await admin.put("/accounts/ACC-1001/limit", json={"limit": "8000.00"})).is_success
    operation = await lowered_limit(gateway)

    response = await rollback(gateway, operation["id"])

    assert (response.status_code, error_code(response)) == (403, "intent_denied")
    details = response.json()["error"]["details"]
    assert details["effect"] == "require_approval"
    assert details["rules"] == ["limit-raise-needs-human"]
    assert await daily_limit(gateway) == "1000.00"
    assert await stored_status(gateway, operation["intent_id"]) == "executed"

    by_operator = await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback")
    assert by_operator.status_code == 200, by_operator.text
    assert await daily_limit(gateway) == "8000.00"
