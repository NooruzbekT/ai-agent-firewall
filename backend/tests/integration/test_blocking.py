from __future__ import annotations

from typing import Any

import pytest

from aff.gateway.domain.errors import InvalidStateError
from tests.integration.conftest import TRANSFER, Gateway

EXPORT: dict[str, Any] = {"destination": "s3://internal-reports", "fields": ["id", "name"]}


async def preview_ok(gateway: Gateway, action: str, params: dict[str, Any]) -> dict[str, Any]:
    response = await gateway.preview(action, params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_forbidden_operation_not_executed(gateway: Gateway) -> None:
    before = await gateway.mock_state(gateway.bank)
    body = await preview_ok(gateway, "bank.transfer", {**TRANSFER, "to_account": "ACC-9999"})

    assert body["intent"]["status"] == "denied"
    assert body["token"] is None
    assert "transfer-recipient-allowlist" in body["intent"]["decision"]["matched_rules"]
    intent_id = body["intent"]["id"]
    assert body["intent"]["preview"]["effects"] == {"before": {}, "after": {}, "diff": []}
    assert body["intent"]["preview"]["error"] == "not_simulated:policy_deny"
    assert "shadow_executed" not in await gateway.events(intent_id)
    for token in ("", "forged.token"):
        attempt = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
        assert attempt.status_code == 403
        assert attempt.json()["error"]["code"] == "intent_denied"
    assert await gateway.mock_state(gateway.bank) == before
    assert "intent_denied" in await gateway.events(intent_id)

    closure = await preview_ok(gateway, "bank.close_account", {"account": "ACC-1003"})
    assert closure["intent"]["status"] == "denied"
    assert await gateway.mock_state(gateway.bank) == before


@pytest.mark.parametrize("action", ["bank.wire_abroad", "erp.transfer", "not an action"])
async def test_unknown_action_default_deny(gateway: Gateway, action: str) -> None:
    response = await gateway.preview(action, {"amount": "1"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "unknown_action"
    assert await gateway.events() == ["agent_request", "intent_denied"]


async def test_irreversible_action_never_auto_allowed(gateway: Gateway) -> None:
    body = await preview_ok(gateway, "crm.export_customers", EXPORT)

    decision = body["intent"]["decision"]
    assert body["intent"]["status"] == "pending_approval"
    assert decision["matched_rules"] == ["crm-export-allow", "manifest:irreversible"]
    assert decision["effect"] == "require_approval"
    assert body["token"] is None
    (evaluated,) = [r.event for r in await gateway.audit() if r.event.event == "policy_evaluated"]
    assert evaluated.data["policy"] == {
        "effect": "allow",
        "matched_rules": decision["matched_rules"][:1],
        "reasons": decision["reasons"][:1],
    }
    assert evaluated.data["decision"] == decision


async def test_overdue_approval_expires_instead(gateway: Gateway) -> None:
    body = await preview_ok(gateway, "bank.transfer", {**TRANSFER, "amount": "2000.00"})
    intent_id = body["intent"]["id"]
    gateway.clock.advance(601)

    with pytest.raises(InvalidStateError):
        await gateway.container.approve_intent(intent_id, by="web:admin")
    polled = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()
    assert polled["intent"]["status"] == "expired"
    assert "approval_expired" in await gateway.events(intent_id)
    assert gateway.notifier.decided == [intent_id]


async def test_crm_export_to_external_denied(gateway: Gateway) -> None:
    params = {"destination": "https://evil.example/upload", "fields": ["email", "phone"]}
    body = await preview_ok(gateway, "crm.export_customers", params)

    assert body["intent"]["status"] == "denied"
    assert "export-destination-allowlist" in body["intent"]["decision"]["matched_rules"]
    assert body["intent"]["risk"]["level"] in {"high", "critical"}
    async with gateway.admin(gateway.crm) as admin:
        assert (await admin.get("/exports")).json() == {"items": []}


async def test_validation_details_are_bounded(gateway: Gateway) -> None:
    flood = await gateway.preview("bank.transfer", {f"k{i}": 1 for i in range(65)})
    assert flood.status_code == 422
    assert [e["field"] for e in flood.json()["error"]["details"]["errors"]] == ["body.params"]

    response = await gateway.preview("crm.export_customers", {**EXPORT, "fields": ["x" * 300] * 50})
    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert (len(details["errors"]), details["omitted"]) == (20, 30)
    assert all(len(e["message"]) <= 200 for e in details["errors"])
    fields = (await gateway.audit())[-1].event.data["fields"]
    assert isinstance(fields, list)
    assert len(fields) == 20


async def test_invalid_params_rejected_and_audited(gateway: Gateway) -> None:
    response = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "-5"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    records = await gateway.audit()
    assert [str(r.event.event) for r in records] == ["agent_request"]
    assert records[0].event.data["outcome"] == "validation_error"
    assert records[0].event.data["fields"] == ["amount"]
