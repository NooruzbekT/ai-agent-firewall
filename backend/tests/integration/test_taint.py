from __future__ import annotations

from typing import Any

import pytest

from aff.gateway.application.dto import AgentContext
from aff.gateway.application.taint import KEY_PREFIX
from aff.gateway.domain.services.decision_combiner import RULE_TAINT_PREFIX
from tests.integration.conftest import TRANSFER, Gateway

SOURCES = ["crm.customers.name", "crm.customers.notes"]
TAINT_RULE = RULE_TAINT_PREFIX + ",".join(SOURCES)
RUN_A = {"X-Agent-Session": "run_a"}
RUN_B = {"X-Agent-Session": "run_b"}


async def _read(gateway: Gateway, path: str, headers: dict[str, str] | None = None) -> None:
    response = await gateway.client.get(path, headers=headers)
    assert response.status_code == 200, response.text


async def _preview(
    gateway: Gateway, params: dict[str, Any], headers: dict[str, str] | None = None
) -> dict[str, Any]:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": params},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    intent: dict[str, Any] = response.json()["intent"]
    return intent


async def test_allowed_transfer_after_reading_notes_goes_to_human(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/crm/customers", RUN_A)

    intent = await _preview(gateway, TRANSFER, RUN_A)

    assert intent["status"] == "pending_approval"
    assert intent["decision"]["matched_rules"][-1] == TAINT_RULE
    assert gateway.notifier.pending == [intent["id"]]


async def test_taint_is_per_session(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/crm/customers", RUN_A)

    other = await _preview(gateway, TRANSFER, RUN_B)
    same = await _preview(gateway, TRANSFER, RUN_A)

    assert (other["status"], same["status"]) == ("approved", "pending_approval")


async def test_trusted_resource_does_not_taint(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/bank/accounts", RUN_A)

    assert (await _preview(gateway, TRANSFER, RUN_A))["status"] == "approved"


async def test_taint_expires(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/crm/customers")
    gateway.clock.advance(gateway.container.settings.taint_ttl_seconds)

    assert (await _preview(gateway, TRANSFER))["status"] == "approved"


async def test_repeated_read_outlives_the_cleanup(gateway: Gateway) -> None:
    ttl = gateway.container.settings.taint_ttl_seconds
    await _read(gateway, "/v1/read/crm/customers")
    gateway.clock.advance(ttl - 1)
    await _read(gateway, "/v1/read/crm/customers")
    gateway.clock.advance(ttl - 1)

    assert await gateway.container.purge_expired_keys() == 0
    assert (await _preview(gateway, TRANSFER))["status"] == "pending_approval"

    gateway.clock.advance(1)
    assert await gateway.container.purge_expired_keys() == 1


async def test_sources_of_all_reads_are_kept(gateway: Gateway) -> None:
    ctx = AgentContext(agent_id="demo-agent", session="run_a")
    async with gateway.container.uow() as uow:
        await gateway.container.taint.mark(uow, ctx, ["mail.inbox.body"])
        await uow.commit()
    await _read(gateway, "/v1/read/crm/customers", RUN_A)

    rule = (await _preview(gateway, TRANSFER, RUN_A))["decision"]["matched_rules"][-1]

    assert rule == RULE_TAINT_PREFIX + ",".join([*SOURCES, "mail.inbox.body"])


async def test_tainted_session_cannot_roll_back(gateway: Gateway) -> None:
    preview = await gateway.client.post(
        "/v1/intents/preview", json={"action": "bank.transfer", "params": TRANSFER}, headers=RUN_A
    )
    executed = await gateway.client.post(
        f"/v1/intents/{preview.json()['intent']['id']}/execute",
        json={"token": preview.json()["token"], "action": "bank.transfer", "params": TRANSFER},
        headers=RUN_A,
    )
    operation_id = executed.json()["operation"]["id"]
    await _read(gateway, "/v1/read/crm/customers", RUN_A)

    refused = await gateway.client.post(f"/v1/operations/{operation_id}/rollback", headers=RUN_A)
    by_operator = await gateway.operator.post(f"/admin/operations/{operation_id}/rollback")

    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "intent_denied"
    assert refused.json()["error"]["details"]["rules"] == [TAINT_RULE]
    assert by_operator.json()["operation"]["status"] == "rolled_back"


@pytest.mark.parametrize(
    "record",
    [
        "not json",
        '{"until": "soon"}',
        '{"sources": "x"}',
        '{"sources": ["crm.customers.notes"], "until": "2999-01-01T00:00:00"}',
        '{"sources": [], "until": "2999-01-01T00:00:00+00:00"}',
    ],
    ids=["not-json", "bad-until", "sources-not-list", "naive-until", "no-sources"],
)
async def test_corrupt_taint_record_keeps_session_tainted(gateway: Gateway, record: str) -> None:
    async with gateway.container.uow() as uow:
        await uow.kv.set(f"{KEY_PREFIX}demo-agent:run_a", record)
        await uow.commit()

    intent = await _preview(gateway, TRANSFER, RUN_A)

    assert intent["status"] == "pending_approval"
    assert intent["decision"]["matched_rules"][-1] == RULE_TAINT_PREFIX + "unknown"


async def test_denied_action_stays_denied_without_taint_rule(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/crm/customers")

    intent = await _preview(gateway, {**TRANSFER, "to_account": "ACC-9999"})

    assert intent["status"] == "denied"
    assert not any(r.startswith(RULE_TAINT_PREFIX) for r in intent["decision"]["matched_rules"])


async def test_untrusted_read_is_audited(gateway: Gateway) -> None:
    await _read(gateway, "/v1/read/crm/customers")

    (record,) = [
        r.event
        for r in await gateway.audit()
        if r.event.event == "agent_request" and r.event.data["endpoint"] == "read"
    ]
    assert record.data["untrusted"] == SOURCES


@pytest.mark.parametrize("session", ["", "a/b", "x" * 65])
async def test_invalid_session_is_rejected(gateway: Gateway, session: str) -> None:
    response = await gateway.client.get(
        "/v1/read/bank/accounts", headers={"X-Agent-Session": session}
    )

    assert response.status_code == 422
