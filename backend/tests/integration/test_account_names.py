from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_rollback import rollback

NAMES = ("Operations", "Payroll")
LIMIT = {"account": "ACC-1001", "limit": "4000.00"}


@pytest.mark.parametrize(
    ("action", "params"), [("bank.transfer", TRANSFER), ("bank.set_daily_limit", LIMIT)]
)
async def test_operator_sees_account_names_and_agent_does_not(
    gateway: Gateway, action: str, params: dict[str, Any]
) -> None:
    preview = await gateway.preview(action, params)
    intent_id = preview.json()["intent"]["id"]
    executed = await gateway.execute(intent_id, preview.json()["token"], action, params)
    operation_id = executed.json()["operation"]["id"]
    reread = await gateway.client.get(f"/v1/intents/{intent_id}")
    undone = await rollback(gateway, operation_id)
    admin = await gateway.operator.get(f"/admin/intents/{intent_id}")

    assert undone.json()["operation"]["status"] == "rolled_back"
    for response in (preview, executed, reread, undone):
        assert response.status_code == 200, response.text
        assert not any(name in response.text for name in NAMES)
    effects = admin.json()["intent"]["preview"]["effects"]
    assert effects["before"]["ACC-1001"]["name"] == "Operations"
    assert not any("name" in item["path"] for item in effects["diff"])
