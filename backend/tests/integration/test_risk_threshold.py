from __future__ import annotations

import pytest

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_limits import approve, preview

LIMIT = "bank.set_daily_limit"


async def test_risky_transfer_allowed_by_the_rules_goes_to_a_human(gateway: Gateway) -> None:
    raised = (await gateway.preview(LIMIT, {"account": "ACC-1003", "limit": "5000"})).json()
    limit = raised["intent"]
    assert limit["status"] == "approved"
    done = await gateway.execute(limit["id"], raised["token"], LIMIT, limit["params"])
    assert done.status_code == 200
    out = {**TRANSFER, "from_account": "ACC-1003", "to_account": "ACC-1001", "amount": "4200"}
    big = await preview(gateway, out)
    await approve(gateway, big)
    token = (await gateway.client.get(f"/v1/intents/{big['intent']['id']}")).json()["token"]
    done = await gateway.execute(big["intent"]["id"], token, "bank.transfer", out)
    assert done.status_code == 200

    rest = await preview(gateway, {**out, "to_account": "ACC-1002", "amount": "790"})

    assert rest["intent"]["status"] == "pending_approval"
    assert rest["intent"]["decision"]["matched_rules"] == ["transfer-allow", "risk:high"]


@pytest.mark.parametrize(
    ("action", "params", "level"),
    [
        (LIMIT, {"account": "ACC-1001", "limit": "1234567890"}, "high"),
        # Дневной лимит счёта меньше: к сумме добавляется предсказанный отказ.
        ("bank.transfer", {**TRANSFER, "amount": "9000"}, "critical"),
    ],
)
async def test_large_values_are_risky(
    gateway: Gateway, action: str, params: dict[str, str], level: str
) -> None:
    created = (await gateway.preview(action, params)).json()["intent"]

    shown = (await gateway.operator.get(f"/admin/intents/{created['id']}")).json()["intent"]

    assert shown["status"] != "approved"
    assert shown["risk"]["level"] == level


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("bank.transfer", {**TRANSFER, "amount": "1000"}),
        (LIMIT, {"account": "ACC-1001", "limit": "5000"}),
    ],
)
async def test_values_within_the_rules_need_no_human(
    gateway: Gateway, action: str, params: dict[str, str]
) -> None:
    created = (await gateway.preview(action, params)).json()["intent"]

    assert created["status"] == "approved"
