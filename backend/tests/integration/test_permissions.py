from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx2
import pytest

from aff.shared.crypto import b64url_decode, b64url_encode
from tests.integration.conftest import TRANSFER, Gateway


async def approved_transfer(gateway: Gateway, **changes: Any) -> tuple[str, str]:
    response = await gateway.preview("bank.transfer", {**TRANSFER, **changes})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"]["status"] == "approved"
    return body["intent"]["id"], body["token"]


async def balance(gateway: Gateway, account: str) -> str:
    async with gateway.admin(gateway.bank) as admin:
        value: str = (await admin.get(f"/accounts/{account}")).json()["balance"]
    return value


def error_code(response: httpx2.Response) -> str:
    code: str = response.json()["error"]["code"]
    return code


@pytest.mark.parametrize("body", [{}, {"token": None}, {"token": ""}])
async def test_execute_without_token_rejected(gateway: Gateway, body: dict[str, Any]) -> None:
    intent_id, _ = await approved_transfer(gateway)
    before = await gateway.mock_state(gateway.bank)

    response = await gateway.client.post(
        f"/v1/intents/{intent_id}/execute",
        json={"action": "bank.transfer", "params": TRANSFER, **body},
    )

    assert response.status_code == 401
    assert error_code(response) == "token_missing"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-Id"]
    assert await gateway.mock_state(gateway.bank) == before
    assert "token_rejected" in await gateway.events()


async def test_param_change_invalidates_token(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    before = await gateway.mock_state(gateway.bank)

    changed = await gateway.execute(intent_id, token, "bank.transfer", {**TRANSFER, "amount": "9"})
    assert changed.status_code == 409
    assert error_code(changed) == "params_mismatch"

    retried = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert retried.status_code == 409
    assert error_code(retried) == "token_revoked"

    intent = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()
    assert intent["intent"]["status"] == "invalidated"
    assert intent["token"] is None
    assert await gateway.mock_state(gateway.bank) == before
    events = await gateway.events(intent_id)
    assert "params_mismatch" in events
    assert "token_revoked" in events


async def test_invalid_params_also_invalidate(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    response = await gateway.execute(intent_id, token, "bank.transfer", {"amount": "x"})
    assert error_code(response) == "params_mismatch"


async def test_token_bound_to_intent_and_action(gateway: Gateway) -> None:
    first_id, first_token = await approved_transfer(gateway)
    second_id, _ = await approved_transfer(gateway, amount="10.00")

    other_intent = await gateway.execute(second_id, first_token, "bank.transfer", TRANSFER)
    assert other_intent.status_code == 409
    assert error_code(other_intent) == "token_intent_mismatch"

    other_action = await gateway.execute(first_id, first_token, "bank.set_daily_limit", TRANSFER)
    assert other_action.status_code == 409
    assert error_code(other_action) == "token_intent_mismatch"

    assert (await gateway.execute(first_id, first_token, "bank.transfer", TRANSFER)).is_success


def _tamper_payload(token: str, **changes: Any) -> str:
    body, signature = token.split(".")
    payload = json.loads(b64url_decode(body))
    payload.update(changes)
    forged = b64url_encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return f"{forged}.{signature}"


async def test_tampered_token_rejected(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    body, signature = token.split(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    forgeries = [
        _tamper_payload(token, exp=4_102_444_800),
        _tamper_payload(token, params_hash="0" * 64),
        f"{body}.{flipped}",
        f"{body}.",
        "not-a-token",
    ]
    for forged in forgeries:
        response = await gateway.execute(intent_id, forged, "bank.transfer", TRANSFER)
        assert response.status_code == 401, forged
        assert error_code(response) == "token_invalid"

    assert (await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)).is_success


async def test_token_reuse_rejected(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    first = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert first.status_code == 200
    assert first.json()["operation"]["status"] == "executed"

    second = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert second.status_code == 409
    assert error_code(second) == "token_already_used"
    assert await balance(gateway, "ACC-1001") == "49750.00"
    assert "token_reuse_attempt" in await gateway.events(intent_id)


async def test_concurrent_execute_only_one_succeeds(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)

    responses = await asyncio.gather(
        *(gateway.execute(intent_id, token, "bank.transfer", TRANSFER) for _ in range(5))
    )

    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409, 409]
    losers = [error_code(r) for r in responses if r.status_code == 409]
    assert losers == ["token_already_used"] * 4
    assert await balance(gateway, "ACC-1001") == "49750.00"


async def test_expired_token_rejected(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    gateway.clock.advance(121)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 401
    assert error_code(response) == "token_expired"
    assert await balance(gateway, "ACC-1001") == "50000.00"


async def test_canonical_params_hash(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    reordered = {"amount": 250, "to_account": " ACC-1002 ", "from_account": "ACC-1001"}

    response = await gateway.execute(intent_id, token, "bank.transfer", reordered)

    assert response.status_code == 200
    assert response.json()["operation"]["params"]["amount"] == "250.00"


async def test_other_agent_cannot_use_or_see_intent(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    async with gateway.other_agent() as other:
        seen = await other.get(f"/v1/intents/{intent_id}")
        assert seen.status_code == 404
        stolen = await other.post(
            f"/v1/intents/{intent_id}/execute",
            json={"token": token, "action": "bank.transfer", "params": TRANSFER},
        )
        assert stolen.status_code == 404
        assert error_code(stolen) == "intent_not_found"
    assert (await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)).is_success


async def test_other_agent_gets_404_even_with_spent_token(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    assert (await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)).is_success
    async with gateway.other_agent() as other:
        reused = await other.post(
            f"/v1/intents/{intent_id}/execute",
            json={"token": token, "action": "bank.transfer", "params": TRANSFER},
        )
    assert reused.status_code == 404
    assert error_code(reused) == "intent_not_found"


async def test_get_intent_returns_live_token_only(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    polled = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()
    assert polled["token"] == token

    await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    after = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()
    assert after["intent"]["status"] == "executed"
    assert after["token"] is None


async def test_upstream_500_on_execute_is_unknown(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    await gateway.chaos(gateway.bank, "error_500")

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 202
    assert response.json()["operation"]["status"] == "unknown"
    assert "operation_unknown" in await gateway.events(intent_id)


async def test_business_rejection_on_execute_is_upstream_error(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    async with gateway.admin(gateway.bank) as admin:
        # Лимит снижается между preview и execute: теперь цель отклоняет перевод.
        lowered = await admin.put("/accounts/ACC-1001/limit", json={"limit": "0.00"})
        assert lowered.status_code == 200

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 502
    assert error_code(response) == "upstream_error"
    assert response.json()["error"]["details"]["operation_id"]
    assert "operation_failed" in await gateway.events(intent_id)
