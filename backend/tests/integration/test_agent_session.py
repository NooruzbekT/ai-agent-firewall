from __future__ import annotations

from tests.integration.conftest import TRANSFER, Gateway

RUN_A = {"X-Agent-Session": "run_a"}
RUN_B = {"X-Agent-Session": "run_b"}
LARGE = {**TRANSFER, "amount": "2500.00"}


async def _preview(gateway: Gateway, params: dict[str, str], headers: dict[str, str]) -> str:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": params},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    intent_id: str = response.json()["intent"]["id"]
    return intent_id


async def test_other_session_cannot_fetch_approved_token(gateway: Gateway) -> None:
    intent_id = await _preview(gateway, TRANSFER, RUN_A)

    other = await gateway.client.get(f"/v1/intents/{intent_id}", headers=RUN_B)
    own = await gateway.client.get(f"/v1/intents/{intent_id}", headers=RUN_A)

    assert other.status_code == 404
    assert other.json()["error"]["code"] == "intent_not_found"
    assert own.json()["token"]


async def test_other_session_cannot_cancel(gateway: Gateway) -> None:
    intent_id = await _preview(gateway, LARGE, RUN_A)

    other = await gateway.client.post(f"/v1/intents/{intent_id}/cancel", headers=RUN_B)
    own = await gateway.client.post(f"/v1/intents/{intent_id}/cancel", headers=RUN_A)

    assert other.status_code == 404
    assert own.json()["intent"]["status"] == "cancelled"


async def test_other_session_does_not_learn_status_from_execute(gateway: Gateway) -> None:
    intent_id = await _preview(gateway, LARGE, RUN_A)
    body = {"action": "bank.transfer", "params": LARGE}

    other = await gateway.client.post(f"/v1/intents/{intent_id}/execute", json=body, headers=RUN_B)
    own = await gateway.client.post(f"/v1/intents/{intent_id}/execute", json=body, headers=RUN_A)

    assert other.json()["error"]["code"] == "token_missing"
    assert own.json()["error"]["code"] == "approval_pending"


async def test_calls_without_header_share_default_session(gateway: Gateway) -> None:
    preview = await gateway.preview("bank.transfer", TRANSFER)
    intent_id = preview.json()["intent"]["id"]

    fetched = await gateway.client.get(f"/v1/intents/{intent_id}")

    assert fetched.json()["token"]
    assert fetched.json()["intent"]["session"] == "default"


async def test_operator_sees_session_of_intent(gateway: Gateway) -> None:
    intent_id = await _preview(gateway, LARGE, RUN_A)

    response = await gateway.operator.get(f"/admin/intents/{intent_id}")

    assert response.json()["intent"]["session"] == "run_a"
