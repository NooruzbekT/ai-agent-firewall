from __future__ import annotations

from typing import Any

from tests.integration.conftest import TRANSFER, Gateway

BIG_TRANSFER = {**TRANSFER, "amount": "2000.00"}
FREEZE = "default_effect: deny\nrules:\n  - {id: freeze, action: bank.transfer, effect: deny}\n"
ALL_NEED_HUMAN = (
    "default_effect: deny\n"
    "rules:\n  - {id: all-need-human, action: bank.transfer, effect: require_approval}\n"
)
ALLOW_ALL = "default_effect: deny\nrules:\n  - {id: open, action: bank.transfer, effect: allow}\n"


def code(response: Any) -> str:
    return str(response.json()["error"]["code"])


async def reload(gateway: Gateway, policy: str) -> None:
    gateway.policies_path.write_text(policy, encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200


async def status(gateway: Gateway, intent_id: str) -> str:
    response = await gateway.operator.get(f"/admin/intents/{intent_id}")
    return str(response.json()["intent"]["status"])


async def preview(gateway: Gateway, params: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = (await gateway.preview("bank.transfer", params)).json()
    return body


async def test_execute_refused_after_policy_now_denies(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    intent_id, token = body["intent"]["id"], body["token"]
    bank_before = await gateway.mock_state(gateway.bank)
    await reload(gateway, FREEZE)

    refused = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert (refused.status_code, code(refused)) == (409, "policy_changed")
    assert refused.json()["error"]["details"]["matched_rules"] == ["freeze"]
    assert await gateway.mock_state(gateway.bank) == bank_before
    assert await status(gateway, intent_id) == "invalidated"
    events = await gateway.events(intent_id)
    assert "policy_changed" in events
    assert "token_revoked" in events
    again = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert code(again) == "token_revoked"


async def test_auto_allowed_intent_needs_a_human_after_tightening(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    await reload(gateway, ALL_NEED_HUMAN)

    refused = await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)

    assert (refused.status_code, code(refused)) == (409, "policy_changed")


async def test_human_approved_intent_survives_require_approval(gateway: Gateway) -> None:
    intent_id = (await preview(gateway, BIG_TRANSFER))["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).status_code == 200
    await reload(gateway, ALL_NEED_HUMAN)
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]

    executed = await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)

    assert executed.status_code == 200


async def test_approve_refused_when_policy_now_denies(gateway: Gateway) -> None:
    intent_id = (await preview(gateway, BIG_TRANSFER))["intent"]["id"]
    await reload(gateway, FREEZE)

    refused = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")

    assert (refused.status_code, code(refused)) == (409, "policy_changed")
    assert await status(gateway, intent_id) == "invalidated"
    assert "policy_changed" in await gateway.events(intent_id)
    assert intent_id in gateway.notifier.decided
    assert "token_issued" not in await gateway.events(intent_id)


async def test_loosened_policy_does_not_skip_the_human(gateway: Gateway) -> None:
    body = await preview(gateway, BIG_TRANSFER)
    await reload(gateway, ALLOW_ALL)

    assert body["token"] is None
    assert await status(gateway, body["intent"]["id"]) == "pending_approval"
    approved = await gateway.operator.post(f"/admin/intents/{body['intent']['id']}/approve")
    assert approved.status_code == 200


async def approved_by_human(gateway: Gateway) -> tuple[str, str]:
    intent_id = (await preview(gateway, BIG_TRANSFER))["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).status_code == 200
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    return intent_id, token


async def event_data(gateway: Gateway, intent_id: str, event: str) -> list[dict[str, Any]]:
    return [
        dict(r.event.data)
        for r in await gateway.audit()
        if r.event.intent_id == intent_id and str(r.event.event) == event
    ]


async def test_human_approved_intent_refused_when_policy_now_denies(gateway: Gateway) -> None:
    intent_id, token = await approved_by_human(gateway)
    await reload(gateway, FREEZE)

    refused = await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)

    assert (refused.status_code, code(refused)) == (409, "policy_changed")
    assert await status(gateway, intent_id) == "invalidated"
    # Карточка в Telegram не должна остаться «Одобрено».
    assert gateway.notifier.decided.count(intent_id) == 2


async def test_auto_allowed_intent_refusal_does_not_touch_telegram(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    await reload(gateway, FREEZE)

    await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)

    assert gateway.notifier.decided == []


async def test_repeat_approve_after_tightening_keeps_the_intent(gateway: Gateway) -> None:
    intent_id, _ = await approved_by_human(gateway)
    await reload(gateway, FREEZE)

    again = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")

    assert (again.status_code, code(again)) == (409, "invalid_state")
    assert await status(gateway, intent_id) == "approved"
    assert "policy_changed" not in await gateway.events(intent_id)


async def test_policy_changed_events_record_the_blocking_rule(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    pending_id = (await preview(gateway, BIG_TRANSFER))["intent"]["id"]
    await reload(gateway, FREEZE)

    await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)
    await gateway.operator.post(f"/admin/intents/{pending_id}/approve")

    on_execute = await event_data(gateway, body["intent"]["id"], "policy_changed")
    assert on_execute == [
        {
            "reason": "policy_changed",
            "intent_id": body["intent"]["id"],
            "effect": "deny",
            "matched_rules": ["freeze"],
        }
    ]
    requests = await event_data(gateway, body["intent"]["id"], "agent_request")
    assert requests[-1]["outcome"] == "policy_changed"
    (on_approve,) = await event_data(gateway, pending_id, "policy_changed")
    assert (on_approve["effect"], on_approve["matched_rules"]) == ("deny", ["freeze"])
    assert on_approve["by"]


async def test_params_mismatch_wins_over_policy_change(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    await reload(gateway, FREEZE)

    refused = await gateway.execute(
        body["intent"]["id"], body["token"], "bank.transfer", {**TRANSFER, "amount": "99.00"}
    )

    assert code(refused) == "params_mismatch"


async def test_expired_token_wins_over_policy_change(gateway: Gateway) -> None:
    body = await preview(gateway, TRANSFER)
    await reload(gateway, FREEZE)
    gateway.clock.advance(3600)

    refused = await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)

    assert code(refused) == "token_expired"


async def test_risk_threshold_sends_an_allowed_operation_to_a_human(gateway: Gateway) -> None:
    await reload(gateway, ALLOW_ALL + "human_from_risk: low\n")
    body = await preview(gateway, TRANSFER)
    intent_id = body["intent"]["id"]

    assert (body["intent"]["status"], body["token"]) == ("pending_approval", None)
    assert body["intent"]["decision"]["matched_rules"] == ["open", "risk:low"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).status_code == 200
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    executed = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert executed.status_code == 200


async def test_unknown_operation_is_not_repeated_when_a_human_is_now_required(
    gateway: Gateway,
) -> None:
    body = await preview(gateway, TRANSFER)
    intent_id = body["intent"]["id"]
    bank_before = await gateway.mock_state(gateway.bank)
    await gateway.chaos(gateway.bank, "error_500")
    unknown = await gateway.execute(intent_id, body["token"], "bank.transfer", TRANSFER)
    assert unknown.json()["operation"]["status"] == "unknown"
    await gateway.chaos(gateway.bank, "none")
    await reload(gateway, ALL_NEED_HUMAN)

    assert await gateway.container.reconcile_operations() == 0

    assert await status(gateway, intent_id) == "unknown"
    assert await gateway.mock_state(gateway.bank) == bank_before
    (blocked,) = await event_data(gateway, intent_id, "policy_changed")
    assert (blocked["effect"], blocked["matched_rules"]) == ("require_approval", ["all-need-human"])
    assert gateway.notifier.alerts


async def test_unknown_operation_approved_by_a_human_is_repeated(gateway: Gateway) -> None:
    intent_id, token = await approved_by_human(gateway)
    await gateway.chaos(gateway.bank, "error_500")
    await gateway.execute(intent_id, token, "bank.transfer", BIG_TRANSFER)
    await gateway.chaos(gateway.bank, "none")
    await reload(gateway, ALL_NEED_HUMAN)

    assert await gateway.container.reconcile_operations() == 1

    assert await status(gateway, intent_id) == "executed"
