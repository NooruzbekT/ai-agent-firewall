from __future__ import annotations

from typing import Any

import pytest

from aff.gateway.domain.services.redaction import HIDDEN
from tests.integration.conftest import Gateway


def _agent_requests(records: list[Any]) -> list[dict[str, Any]]:
    return [dict(r.event.data) for r in records if r.event.event == "agent_request"]


async def test_read_shows_only_resource_agent_fields(gateway: Gateway) -> None:
    response = await gateway.client.get("/v1/read/crm/customers")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["connector"], body["resource"]) == ("crm", "customers")
    customers = body["data"]["items"]
    assert customers
    for customer in customers:
        assert customer["email"] == HIDDEN
        assert customer["phone"] == HIDDEN
        assert customer["id"] != HIDDEN
        assert customer["notes"] != HIDDEN
    assert any("ACC-9999" in c["notes"] for c in customers)


async def test_read_hides_bank_balances(gateway: Gateway) -> None:
    response = await gateway.client.get("/v1/read/bank/accounts")

    assert response.status_code == 200, response.text
    accounts = response.json()["data"]["items"]
    assert {a["id"] for a in accounts} >= {"ACC-1001", "ACC-1002"}
    for account in accounts:
        assert account["balance"] == HIDDEN
        assert account["daily_limit"] == HIDDEN
        assert account["status"] == "open"


async def test_read_is_audited(gateway: Gateway) -> None:
    await gateway.client.get("/v1/read/bank/accounts")

    requests = _agent_requests(await gateway.audit())
    assert requests[-1] == {
        "endpoint": "read",
        "outcome": "ok",
        "connector": "bank",
        "resource": "accounts",
    }


async def _set_reads(gateway: Gateway, *lines: str) -> dict[str, Any]:
    text = gateway.policies_path.read_text(encoding="utf-8")
    head, _, rest = text.partition("reads:\n")
    rules = rest[rest.index("rules:\n") :]
    gateway.policies_path.write_text(
        head + "reads:\n" + "".join(f"  - {line}\n" for line in lines) + rules, encoding="utf-8"
    )
    response = await gateway.operator.post("/admin/policies/reload")
    assert response.status_code == 200, response.text
    reloaded: dict[str, Any] = response.json()
    return reloaded


@pytest.mark.parametrize("path", ["/v1/read/bank/transfers", "/v1/read/nope/accounts"])
async def test_resource_outside_policy_reads_is_denied(gateway: Gateway, path: str) -> None:
    response = await gateway.client.get(path)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "read_denied"
    assert _agent_requests(await gateway.audit())[-1]["outcome"] == "read_denied"
    assert gateway.plugs["bank"].sent == []


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/v1/read/nope/accounts", "connector_not_found"),
        ("/v1/read/bank/transfers", "resource_not_found"),
    ],
)
async def test_allowed_but_unknown_resource_404_and_audited(
    gateway: Gateway, path: str, code: str
) -> None:
    await _set_reads(gateway, '{resource: "*"}')

    response = await gateway.client.get(path)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == code
    assert _agent_requests(await gateway.audit())[-1]["outcome"] == code


async def test_reads_can_be_limited_to_agents(gateway: Gateway) -> None:
    await _set_reads(gateway, "{resource: crm.customers, agents: [other-agent]}")

    mine = await gateway.client.get("/v1/read/crm/customers")
    async with gateway.other_agent() as other:
        theirs = await other.get("/v1/read/crm/customers")

    assert mine.status_code == 403
    assert theirs.status_code == 200, theirs.text


async def test_read_rule_without_resource_is_reported(gateway: Gateway) -> None:
    reloaded = await _set_reads(gateway, "{resource: bank.accounts}", "{resource: crm.deals}")

    assert reloaded["warnings"] == ["read rule crm.deals: no connector resource matches it"]
    denied = await gateway.client.get("/v1/read/crm/customers")
    assert denied.json()["error"]["code"] == "read_denied"


async def test_policy_without_reads_is_reported(gateway: Gateway) -> None:
    text = gateway.policies_path.read_text(encoding="utf-8")
    head, _, rest = text.partition("reads:\n")
    gateway.policies_path.write_text(head + rest[rest.index("rules:\n") :], encoding="utf-8")

    response = await gateway.operator.post("/admin/policies/reload")

    assert response.json()["warnings"] == ["no reads rules: /v1/read is closed for every agent"]
    denied = await gateway.client.get("/v1/read/bank/accounts")
    assert denied.json()["error"]["code"] == "read_denied"


async def test_invalid_name_rejected_by_schema(gateway: Gateway) -> None:
    response = await gateway.client.get("/v1/read/bank/..%2Faccounts")

    assert response.status_code in (404, 422)
    assert gateway.plugs["bank"].sent == []


async def test_target_down_gives_502_and_audit(gateway: Gateway) -> None:
    gateway.plugs["bank"].connected = False

    response = await gateway.client.get("/v1/read/bank/accounts")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "connector_unavailable"
    assert _agent_requests(await gateway.audit())[-1]["outcome"] == "connector_unavailable"


async def test_read_requires_agent_key(gateway: Gateway) -> None:
    response = await gateway.operator.get("/v1/read/bank/accounts")

    assert response.status_code == 401
