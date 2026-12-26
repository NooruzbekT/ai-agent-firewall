from __future__ import annotations

import httpx2
import pytest

from tests.integration.conftest import ADMIN_KEY, AGENT_KEY, TRANSFER, Gateway

NAMED = {"X-Operator-Name": "aigul"}


async def _pending(gateway: Gateway) -> str:
    response = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "5000.00"})
    intent = response.json()["intent"]
    assert intent["status"] == "pending_approval"
    return str(intent["id"])


@pytest.mark.parametrize(
    ("decision", "event"),
    [("approve", "approval_granted"), ("reject", "approval_rejected")],
)
async def test_decision_is_signed_with_the_operator_name(
    gateway: Gateway, decision: str, event: str
) -> None:
    intent_id = await _pending(gateway)

    response = await gateway.operator.post(f"/admin/intents/{intent_id}/{decision}", headers=NAMED)

    assert response.json()["intent"]["decided_by"] == "web:aigul"
    actors = [r.event.actor for r in await gateway.audit() if r.event.event == event]
    assert actors == ["web:aigul"]
    seen_by_agent = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["intent"]
    assert seen_by_agent["decided_by"] == "human"


@pytest.mark.parametrize("name", ["", "Aigul", "a b", "telegram:1", "a" * 33, "айгуль"])
async def test_malformed_name_decides_nothing(gateway: Gateway, name: str) -> None:
    intent_id = await _pending(gateway)

    response = await gateway.operator.post(
        f"/admin/intents/{intent_id}/approve", headers={b"X-Operator-Name": name.encode()}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert (intent["status"], intent["decided_by"]) == ("pending_approval", None)


@pytest.mark.parametrize("name", ["aigul", "a b"])
@pytest.mark.parametrize("keys", [{}, {"X-Admin-Key": AGENT_KEY}, {"X-Agent-Key": AGENT_KEY}])
async def test_name_is_worth_nothing_without_the_admin_key(
    gateway: Gateway, keys: dict[str, str], name: str
) -> None:
    intent_id = await _pending(gateway)
    assert ADMIN_KEY not in keys.values()

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=gateway.app), base_url="http://gateway"
    ) as stranger:
        response = await stranger.post(
            f"/admin/intents/{intent_id}/approve", headers={**keys, "X-Operator-Name": name}
        )

    assert response.status_code == 401
    # Имя не проверяется раньше ключа: иначе попытка входа не попала бы в журнал.
    assert (await gateway.events())[-1] == "auth_failed"
