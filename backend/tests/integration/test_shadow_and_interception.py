from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest

from aff.gateway.domain.services.redaction import HIDDEN
from tests.integration.conftest import AGENT_KEY, TRANSFER, Gateway

PREVIEWS: list[tuple[str, dict[str, Any]]] = [
    ("bank.transfer", TRANSFER),
    ("bank.transfer", {**TRANSFER, "amount": "2000.00"}),
    ("bank.set_daily_limit", {"account": "ACC-1002", "limit": "9000.00"}),
    ("bank.close_account", {"account": "ACC-1003"}),
    ("crm.update_customer", {"customer_id": "CUS-1002", "tier": "gold"}),
    ("crm.delete_customer", {"customer_id": "CUS-1001"}),
    ("crm.export_customers", {"destination": "s3://internal-reports", "fields": ["email"]}),
]


async def test_preview_has_no_side_effects(gateway: Gateway) -> None:
    bank_before = await gateway.mock_state(gateway.bank)
    crm_before = await gateway.mock_state(gateway.crm)

    for action, params in PREVIEWS:
        assert (await gateway.preview(action, params)).status_code == 200

    assert await gateway.mock_state(gateway.bank) == bank_before
    assert await gateway.mock_state(gateway.crm) == crm_before
    async with gateway.admin(gateway.crm) as admin:
        assert (await admin.get("/exports")).json() == {"items": []}


async def test_preview_shows_effects_and_risk(gateway: Gateway) -> None:
    response = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})
    intent = response.json()["intent"]

    # Агент видит, какие записи затронуты, но не значения: у банка `agent_fields` пуст.
    effects = intent["preview"]["effects"]
    assert set(effects["before"]) == {"ACC-1001", "ACC-1002"}
    assert effects["before"]["ACC-1001"]["balance"] == HIDDEN
    assert effects["after"]["ACC-1002"]["balance"] == HIDDEN
    assert effects["diff"] == []
    assert "20000.00" not in response.text
    assert intent["preview"]["simulation"] == "native"
    assert intent["preview"]["would_succeed"] is True
    assert intent["decision"]["matched_rules"] == ["transfer-large-needs-human"]
    assert intent["risk"]["score"] is None
    assert intent["risk"]["level"] in {"medium", "high", "critical"}
    assert "counterparty not seen before" in intent["risk"]["factors"]
    assert not any("balance" in f for f in intent["risk"]["factors"])
    assert intent["expires_at"] is not None


async def test_counterparty_is_remembered(gateway: Gateway) -> None:
    first = (await gateway.preview("bank.transfer", TRANSFER)).json()
    executed = await gateway.execute(
        first["intent"]["id"], first["token"], "bank.transfer", TRANSFER
    )
    assert executed.status_code == 200

    again = (await gateway.preview("bank.transfer", TRANSFER)).json()
    assert "counterparty not seen before" not in again["intent"]["risk"]["factors"]


async def test_snapshot_simulation_for_api_without_dry_run(gateway: Gateway) -> None:
    params = {"customer_id": "CUS-1002", "tier": "gold"}
    intent = (await gateway.preview("crm.update_customer", params)).json()["intent"]

    assert intent["preview"]["simulation"] == "snapshot"
    diff = {d["path"]: (d["before"], d["after"]) for d in intent["preview"]["effects"]["diff"]}
    assert diff == {"CUS-1002.tier": ("standard", "gold")}


async def test_admin_sees_full_effects(gateway: Gateway) -> None:
    response = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})
    intent_id = response.json()["intent"]["id"]

    full = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]

    diff = {d["path"]: (d["before"], d["after"]) for d in full["preview"]["effects"]["diff"]}
    assert diff["ACC-1001.balance"] == ("50000.00", "48000.00")
    assert diff["ACC-1002.balance"] == ("20000.00", "22000.00")
    assert full["risk"]["score"] > 0
    assert "amount is 4% of source balance" in full["risk"]["factors"]


async def test_agent_rereading_intent_sees_no_score(gateway: Gateway) -> None:
    response = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})
    intent_id = response.json()["intent"]["id"]

    stored = await gateway.client.get(
        f"/v1/intents/{intent_id}", headers={"X-Agent-Key": AGENT_KEY}
    )

    risk = stored.json()["intent"]["risk"]
    assert risk["score"] is None
    assert not any("balance" in f for f in risk["factors"])


async def test_agent_risk_does_not_depend_on_the_balance(gateway: Gateway) -> None:
    """Иначе подбором суммы через preview агент восстановил бы остаток счёта."""
    tiny = (await gateway.preview("bank.transfer", {**TRANSFER, "amount": "1.00"})).json()
    share = (await gateway.preview("bank.transfer", {**TRANSFER, "amount": "700.00"})).json()

    admin = (await gateway.operator.get(f"/admin/intents/{share['intent']['id']}")).json()
    assert "amount is 1% of source balance" in admin["intent"]["risk"]["factors"]
    assert tiny["intent"]["risk"] == share["intent"]["risk"]


async def test_hidden_value_cannot_be_confirmed_by_guessing(gateway: Gateway) -> None:
    first = await gateway.preview(
        "crm.update_customer", {"customer_id": "CUS-1002", "tier": "gold"}
    )
    admin = (await gateway.operator.get(f"/admin/intents/{first.json()['intent']['id']}")).json()
    real = admin["intent"]["preview"]["effects"]["before"]["CUS-1002"]["email"]

    right = await gateway.preview("crm.update_customer", {"customer_id": "CUS-1002", "email": real})
    wrong = await gateway.preview(
        "crm.update_customer", {"customer_id": "CUS-1002", "email": "guess@example.com"}
    )

    assert right.json()["intent"]["preview"] == wrong.json()["intent"]["preview"]


async def test_agent_does_not_learn_who_approved(gateway: Gateway) -> None:
    body = (await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})).json()
    intent_id = body["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).status_code == 200

    agent_view = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["intent"]
    admin_view = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]

    assert agent_view["decided_by"] == "human"
    assert admin_view["decided_by"] != "human"


async def test_bank_execute_result_is_hidden_from_the_agent(gateway: Gateway) -> None:
    body = (await gateway.preview("bank.transfer", TRANSFER)).json()

    executed = await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)

    assert executed.status_code == 200
    leaves: list[object] = []

    def collect(value: object) -> None:
        if isinstance(value, dict):
            for v in value.values():
                collect(v)
        elif isinstance(value, list):
            for v in value:
                collect(v)
        else:
            leaves.append(value)

    collect(executed.json()["operation"]["result"])
    assert leaves
    assert set(leaves) == {HIDDEN}


async def test_agent_never_sees_customer_pii(gateway: Gateway) -> None:
    params = {"customer_id": "CUS-1002", "email": "new@example.com"}
    preview = await gateway.preview("crm.update_customer", params)
    body = preview.json()
    intent_id = body["intent"]["id"]
    customer = body["intent"]["preview"]["effects"]["before"]["CUS-1002"]
    assert customer["tier"] == "standard"
    assert customer["email"] == customer["name"] == customer["phone"] == HIDDEN

    stored = await gateway.client.get(
        f"/v1/intents/{intent_id}", headers={"X-Agent-Key": AGENT_KEY}
    )
    approved = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert approved.status_code == 200
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    executed = await gateway.execute(intent_id, token, "crm.update_customer", params)
    assert executed.status_code == 200
    result = executed.json()["operation"]["result"]
    assert result["customer"]["tier"] == "standard"
    assert result["customer"]["email"] == result["previous"]["email"] == HIDDEN

    admin = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()
    real_email = admin["intent"]["preview"]["effects"]["before"]["CUS-1002"]["email"]
    assert real_email != HIDDEN
    for response in (preview, stored, executed):
        assert real_email not in response.text


@pytest.mark.parametrize("mode", ["error_500", "timeout"])
async def test_fail_closed_when_connector_down(gateway: Gateway, mode: str) -> None:
    gateway.bank.reconfigure(timeout_delay_seconds=3.0)
    await gateway.chaos(gateway.bank, mode)

    body = (await gateway.preview("bank.transfer", TRANSFER)).json()

    assert body["intent"]["status"] == "denied"
    assert body["token"] is None
    assert "shadow_failed" in body["intent"]["decision"]["matched_rules"]
    assert body["intent"]["risk"]["level"] == "critical"
    assert "shadow_failed" in await gateway.events(body["intent"]["id"])


async def test_fail_closed_when_connector_unreachable(gateway: Gateway) -> None:
    gateway.plugs["crm"].connected = False

    params = {"customer_id": "CUS-1002", "tier": "gold"}
    body = (await gateway.preview("crm.update_customer", params)).json()

    assert body["intent"]["status"] == "denied"
    assert body["token"] is None
    assert body["intent"]["preview"]["error"] == "connector_unavailable"
    events = await gateway.events(body["intent"]["id"])
    assert "shadow_failed" in events
    assert "connector_unavailable" in events


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("POST", "/v1/intents/preview", {"params": {}}, 422),
        ("POST", "/v1/intents/preview", {"action": "bank.transfer", "params": "leak-me"}, 422),
        ("POST", "/v1/intents/int_1/execute", {"token": "t", "extra": 1}, 422),
        ("GET", "/v1/nothing-here", None, 404),
    ],
)
async def test_rejected_calls_are_audited(
    gateway: Gateway, method: str, path: str, body: object, status: int
) -> None:
    response = await gateway.client.request(method, path, json=body)

    assert response.status_code == status
    records = await gateway.audit()
    assert [str(r.event.event) for r in records] == ["agent_request"]
    data = records[0].event.data
    assert data["path"] == path
    assert data["outcome"] in {"validation_error", "not_found"}
    assert records[0].event.agent_id == "demo-agent"
    assert "leak-me" not in str(data)


async def test_internal_error_is_audited(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(gateway.container, "get_intent", broken)
    transport = httpx2.ASGITransport(app=gateway.app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://gateway", headers={"X-Agent-Key": AGENT_KEY}
    ) as client:
        response = await client.get("/v1/intents/int_1", headers={"X-Request-Id": "req-500"})

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert response.headers["X-Request-Id"] == "req-500"
    (record,) = await gateway.audit()
    assert record.event.data["outcome"] == "internal_error"
    assert record.event.data["endpoint"] == "get_intent"
    assert record.event.request_id == "req-500"


@pytest.mark.parametrize("streamed", [False, True])
async def test_oversized_body_gets_the_error_envelope(gateway: Gateway, streamed: bool) -> None:
    content = b'{"action": "bank.transfer", "params": {"x": "' + b"a" * 300_000 + b'"}}'

    async def chunks() -> AsyncIterator[bytes]:
        yield content[:1000]
        yield content[1000:]

    response = await gateway.client.post(
        "/v1/intents/preview",
        content=chunks() if streamed else content,
        headers={"Content-Type": "application/json", "X-Request-Id": "req-big"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    assert response.json()["error"]["request_id"] == "req-big"
    assert response.headers["X-Request-Id"] == "req-big"
    (record,) = await gateway.audit()
    assert record.event.data["outcome"] == "payload_too_large"


async def test_unknown_route_without_key_is_auth_failure(gateway: Gateway) -> None:
    gateway.client.headers.pop("X-Agent-Key")
    response = await gateway.client.get("/v1/nothing-here")
    assert response.status_code == 404
    assert await gateway.events() == ["auth_failed"]


@pytest.mark.parametrize("key", [None, "wrong-key", AGENT_KEY + "x"])
async def test_unknown_agent_key_rejected(gateway: Gateway, key: str | None) -> None:
    headers = {"X-Agent-Key": key} if key is not None else {}
    gateway.client.headers.pop("X-Agent-Key")

    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": TRANSFER},
        headers=headers,
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    records = await gateway.audit()
    assert [str(r.event.event) for r in records] == ["auth_failed"]
    assert records[0].event.data["path"] == "/v1/intents/preview"
    assert records[0].event.request_id == response.headers["X-Request-Id"]
    if key is not None:
        assert key not in str(records[0].event.data)


async def test_every_gateway_call_is_audited(gateway: Gateway) -> None:
    preview = (await gateway.preview("bank.transfer", TRANSFER)).json()
    intent_id = preview["intent"]["id"]
    calls = [
        await gateway.client.get("/v1/actions"),
        await gateway.client.get("/v1/tools"),
        await gateway.client.get(f"/v1/intents/{intent_id}"),
        await gateway.execute(intent_id, preview["token"], "bank.transfer", TRANSFER),
        await gateway.preview("bank.unknown", {}),
    ]
    assert [c.status_code for c in calls] == [200, 200, 200, 200, 404]

    records = await gateway.audit()
    requests = [r for r in records if str(r.event.event) == "agent_request"]
    assert len(requests) == 6
    assert all(r.event.agent_id == "demo-agent" for r in requests)


async def test_catalog_and_tools(gateway: Gateway) -> None:
    actions = (await gateway.client.get("/v1/actions")).json()["items"]
    names = {a["name"] for a in actions}
    assert {"bank.transfer", "crm.export_customers"} <= names
    export = next(a for a in actions if a["name"] == "crm.export_customers")
    assert export["schema"]["properties"]["fields"]["items"]["enum"]
    assert export["reversibility"] == "irreversible"

    tools = (await gateway.client.get("/v1/tools")).json()["tools"]
    transfer = next(t for t in tools if t["function"]["name"] == "bank__transfer")
    assert transfer["type"] == "function"
    assert transfer["function"]["parameters"]["properties"]["amount"]["exclusiveMinimum"] == 0


async def test_error_envelope_for_unknown_route(gateway: Gateway) -> None:
    response = await gateway.client.get("/v1/nothing-here")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert response.headers["X-Request-Id"].startswith("req_")


async def test_health(gateway: Gateway) -> None:
    gateway.client.headers.pop("X-Agent-Key")
    assert (await gateway.client.get("/health")).json() == {"status": "ok"}


async def test_reason_is_folded_into_one_line(gateway: Gateway) -> None:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": TRANSFER, "reason": "pay\nparams:\nx"},
    )
    assert response.status_code == 200
    assert response.json()["intent"]["reason"] == "pay params: x"


@pytest.mark.parametrize("reason", ["ok\u202eabc", "a\u200bb", "a\x00b"])
async def test_reason_with_invisible_chars_is_rejected(gateway: Gateway, reason: str) -> None:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": TRANSFER, "reason": reason},
    )
    assert response.status_code == 422
