from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aff.shared.crypto import sha256_hex
from tests.integration.conftest import AGENT_KEY, CONFIG, TRANSFER, Gateway, GatewayFactory

BIG_TRANSFER = {**TRANSFER, "amount": "2000.00"}


def code(response: Any) -> str:
    return str(response.json()["error"]["code"])


async def pending(gateway: Gateway) -> str:
    response = await gateway.client.post(
        "/v1/intents/preview",
        json={"action": "bank.transfer", "params": BIG_TRANSFER, "reason": "pay the invoice"},
    )
    body = response.json()
    assert body["intent"]["status"] == "pending_approval"
    assert body["token"] is None
    return str(body["intent"]["id"])


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        ({}, "missing_admin_key"),
        ({"X-Admin-Key": "wrong"}, "invalid_admin_key"),
        ({"X-Agent-Key": AGENT_KEY}, "missing_admin_key"),
    ],
)
async def test_admin_requires_admin_key(
    gateway: Gateway, headers: dict[str, str], reason: str
) -> None:
    gateway.client.headers.pop("X-Agent-Key")
    response = await gateway.client.get("/admin/intents", headers=headers)

    assert response.status_code == 401
    assert code(response) == "unauthorized"
    records = await gateway.audit()
    assert [str(r.event.event) for r in records] == ["auth_failed"]
    assert records[0].event.data["reason"] == reason


async def test_risky_operation_requires_approval(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    assert gateway.notifier.pending == [intent_id]
    early = await gateway.execute(intent_id, None, "bank.transfer", BIG_TRANSFER)
    assert code(early) == "approval_pending"

    shown = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert shown["reason"] == "pay the invoice"
    assert shown["expires_at"] == "2026-12-20T10:10:00Z"

    approved = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert approved.status_code == 200
    intent = approved.json()["intent"]
    assert (intent["status"], intent["decided_by"]) == ("approved", "web:admin")
    assert gateway.notifier.decided == [intent_id]

    polled = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()
    # Та же сумма в другой записи совпадает с одобренной.
    params = {**BIG_TRANSFER, "amount": "2000"}
    executed = await gateway.execute(intent_id, polled["token"], "bank.transfer", params)
    assert executed.status_code == 200
    assert executed.json()["operation"]["status"] == "executed"
    events = await gateway.events(intent_id)
    assert events.index("approval_requested") < events.index("approval_granted")
    assert events.index("token_issued") < events.index("operation_executed")
    granted = next(r for r in await gateway.audit() if str(r.event.event) == "approval_granted")
    assert granted.event.actor == "web:admin"


async def test_rejected_approval_never_executes(gateway: Gateway) -> None:
    before = await gateway.mock_state(gateway.bank)
    intent_id = await pending(gateway)

    rejected = await gateway.operator.post(f"/admin/intents/{intent_id}/reject")
    assert rejected.json()["intent"]["status"] == "rejected"

    assert (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"] is None
    attempt = await gateway.execute(intent_id, None, "bank.transfer", BIG_TRANSFER)
    assert attempt.status_code == 401
    again = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert (again.status_code, code(again)) == (409, "invalid_state")
    assert await gateway.mock_state(gateway.bank) == before
    missing = await gateway.operator.post("/admin/intents/int_missing/approve")
    assert (missing.status_code, code(missing)) == (404, "intent_not_found")


async def test_overdue_approval_expires(gateway: Gateway) -> None:
    intent_id = await pending(gateway)
    gateway.clock.advance(599)
    assert await gateway.container.expire_intents() == 0

    gateway.clock.advance(1)
    assert await gateway.container.expire_intents() == 1

    detail = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()
    assert detail["intent"]["status"] == "expired"
    assert "approval_expired" in await gateway.events(intent_id)
    assert gateway.notifier.decided == [intent_id]
    late = await gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    assert late.status_code == 409


async def test_unused_approved_intent_expires_with_its_token(gateway: Gateway) -> None:
    body = (await gateway.preview("bank.transfer", TRANSFER)).json()
    intent_id, token = body["intent"]["id"], body["token"]
    gateway.clock.advance(120)

    assert await gateway.container.expire_intents() == 1

    attempt = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert (attempt.status_code, code(attempt)) == (401, "token_expired")
    detail = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()
    assert detail["intent"]["status"] == "expired"
    async with gateway.container.uow() as uow:
        stored = await uow.tokens.get_by_intent(intent_id)
    assert stored is not None
    assert str(stored.status) == "expired"
    expired = next(r.event for r in await gateway.audit() if str(r.event.event) == "intent_expired")
    assert expired.data == {"reason": "token_expired", "jti": stored.jti}


async def test_lists_filter_and_page(gateway: Gateway) -> None:
    first = (await gateway.preview("bank.transfer", TRANSFER)).json()
    await gateway.execute(first["intent"]["id"], first["token"], "bank.transfer", TRANSFER)
    await gateway.preview("bank.transfer", TRANSFER)
    pending_id = await pending(gateway)

    only_pending = (
        await gateway.operator.get("/admin/intents", params={"status": "pending_approval"})
    ).json()
    assert [i["id"] for i in only_pending["items"]] == [pending_id]

    page = (await gateway.operator.get("/admin/intents", params={"limit": 2})).json()
    assert len(page["items"]) == 2
    rest = (
        await gateway.operator.get(
            "/admin/intents", params={"limit": 2, "cursor": page["next_cursor"]}
        )
    ).json()
    assert [i["id"] for i in rest["items"]] == [first["intent"]["id"]]
    assert rest["next_cursor"] is None

    operations = (
        await gateway.operator.get("/admin/operations", params={"action": "bank.transfer"})
    ).json()
    assert [o["intent_id"] for o in operations["items"]] == [first["intent"]["id"]]

    audit = (
        await gateway.operator.get(
            "/admin/audit", params={"event": "agent_request", "intent_id": pending_id}
        )
    ).json()
    assert [e["event"] for e in audit["items"]] == ["agent_request"]
    assert audit["items"][0]["hash"]

    detail = (await gateway.operator.get(f"/admin/intents/{first['intent']['id']}")).json()
    assert detail["operation"]["status"] == "executed"
    bad = await gateway.operator.get("/admin/intents", params={"status": "nope"})
    assert bad.status_code == 422


async def test_audit_verify(gateway: Gateway) -> None:
    await pending(gateway)
    verify = (await gateway.operator.get("/admin/audit/verify")).json()
    assert verify == {
        "valid": True,
        "checked": len(await gateway.journal()),
        "broken_at": None,
        "anchor_mismatch": False,
        "state_checked": 1,
        "state_mismatches": [],
    }


@pytest.mark.parametrize("cursor", ["9" * 20, str(2**63), "-1", "1e3"])
async def test_bad_audit_cursor_is_rejected(gateway: Gateway, cursor: str) -> None:
    response = await gateway.operator.get("/admin/audit", params={"cursor": cursor})
    assert (response.status_code, code(response)) == (422, "validation_error")


async def test_auth_failure_path_is_truncated(gateway: Gateway) -> None:
    gateway.client.headers.pop("X-Agent-Key")
    await gateway.client.get("/v1/" + "x" * 5000)
    (record,) = await gateway.audit()
    assert str(record.event.event) == "auth_failed"
    assert record.event.data["path"] == ("/v1/" + "x" * 5000)[:256]


async def test_policy_reload(gateway: Gateway) -> None:
    shown = (await gateway.operator.get("/admin/policies")).json()
    assert shown["raw"] == gateway.policies_path.read_text(encoding="utf-8")
    assert shown["warnings"] == []
    assert any(r["id"] == "transfer-large-needs-human" for r in shown["rules"])
    assert shown["reads"] == [
        {"resource": "bank.accounts", "agents": None},
        {"resource": "crm.customers", "agents": None},
    ]

    gateway.policies_path.write_text(
        "default_effect: deny\nrules:\n  - {id: freeze, action: bank.transfer, effect: deny}\n",
        encoding="utf-8",
    )
    reloaded = await gateway.operator.post("/admin/policies/reload")
    assert reloaded.status_code == 200
    assert [r["id"] for r in reloaded.json()["rules"]] == ["freeze"]
    body = (await gateway.preview("bank.transfer", TRANSFER)).json()
    assert body["intent"]["status"] == "denied"

    gateway.policies_path.write_text("rules: [", encoding="utf-8")
    broken = await gateway.operator.post("/admin/policies/reload")
    assert (broken.status_code, code(broken)) == (422, "validation_error")
    still = (await gateway.operator.get("/admin/policies")).json()
    assert [r["id"] for r in still["rules"]] == ["freeze"]

    reloads = [r.event for r in await gateway.audit() if str(r.event.event) == "policy_reloaded"]
    assert [e.data["ok"] for e in reloads] == [True, False]
    assert {e.actor for e in reloads} == {"web:admin"}


@pytest.mark.parametrize("action", ["bank.tranfer", "bnak.*"])
async def test_misspelt_action_keeps_the_previous_policy(gateway: Gateway, action: str) -> None:
    gateway.policies_path.write_text(
        "default_effect: require_approval\nrules:\n"
        f"  - {{id: freeze, action: '{action}', effect: deny}}\n",
        encoding="utf-8",
    )

    refused = await gateway.operator.post("/admin/policies/reload")

    assert (refused.status_code, code(refused)) == (422, "validation_error")
    error = refused.json()["error"]["details"]["error"]
    assert f"rule freeze: no connector action matches '{action}'" in error
    rules = (await gateway.operator.get("/admin/policies")).json()["rules"]
    assert "transfer-hard-limit" in [r["id"] for r in rules]


@pytest.mark.parametrize(
    ("right", "wrong", "action", "params"),
    [
        ("field: to_account", "field: to_acount", "bank.transfer", {"to_account": "ACC-9999"}),
        ("field: amount, op: gt, value: 10000", "field: amuont, op: gt, value: 10000", "", {}),
        ("field: destination", "field: destnation", "", {}),
        ("value: [email, phone]", "value: [emial, phone]", "", {}),
    ],
    ids=["recipient", "hard-limit", "export", "enum-value"],
)
async def test_misspelt_condition_keeps_the_ban(
    gateway: Gateway, right: str, wrong: str, action: str, params: dict[str, str]
) -> None:
    raw = gateway.policies_path.read_text(encoding="utf-8")
    assert raw.count(right) == 1
    gateway.policies_path.write_text(raw.replace(right, wrong), encoding="utf-8")

    refused = await gateway.operator.post("/admin/policies/reload")

    assert (refused.status_code, code(refused)) == (422, "validation_error")
    if action:
        intent = (await gateway.preview(action, {**TRANSFER, **params})).json()["intent"]
        assert intent["status"] == "denied"


async def test_misspelt_action_stops_the_startup(
    make_gateway: GatewayFactory, tmp_path: Path
) -> None:
    policies = tmp_path / "misspelt.yaml"
    policies.write_text(
        "rules: [{id: freeze, action: bank.tranfer, effect: deny}]", encoding="utf-8"
    )

    with pytest.raises(ValueError, match=r"rule freeze: no connector action matches"):
        await make_gateway(policies_path=policies)


async def test_rule_of_a_revoked_agent_is_a_warning(gateway: Gateway) -> None:
    raw = gateway.policies_path.read_text(encoding="utf-8")
    rule = "rules:\n  - {id: ban, action: '*', effect: deny, agents: [demo-agent, leaked]}\n"
    gateway.policies_path.write_text(raw.replace("rules:\n", rule), encoding="utf-8")

    reloaded = await gateway.operator.post("/admin/policies/reload")

    assert reloaded.status_code == 200
    assert reloaded.json()["warnings"] == ["rule ban: agent 'leaked' has no API key"]
    shown = (await gateway.operator.get("/admin/policies")).json()
    assert shown["warnings"] == reloaded.json()["warnings"]


async def test_policy_reload_reports_warnings(gateway: Gateway) -> None:
    gateway.policies_path.write_text(
        "reads: [{resource: bank.accounts}]\n"
        "rules:\n"
        "  - id: memo\n"
        "    action: bank.transfer\n"
        "    effect: deny\n"
        "    conditions: [{field: memo, op: eq, value: red}]\n",
        encoding="utf-8",
    )
    reloaded = (await gateway.operator.post("/admin/policies/reload")).json()

    assert reloaded["warnings"] == [
        "rule memo: field 'memo' is optional in bank.transfer;"
        " the condition does not fire when it is omitted"
    ]
    assert (await gateway.operator.get("/admin/policies")).json()["warnings"] == reloaded[
        "warnings"
    ]
    record = next(r.event for r in await gateway.audit() if str(r.event.event) == "policy_reloaded")
    assert record.data == {
        "ok": True,
        "sha256": reloaded["sha256"],
        "previous_sha256": sha256_hex((CONFIG / "policies.yaml").read_text(encoding="utf-8")),
        "rules": 1,
        "warnings": reloaded["warnings"],
    }


async def test_journal_names_the_policy_behind_each_decision(gateway: Gateway) -> None:
    active = (await gateway.operator.get("/admin/policies")).json()
    assert active["sha256"] == sha256_hex(active["raw"])
    intent = (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]

    journal = await gateway.journal()

    first = journal[0].event
    assert (str(first.event), first.actor) == ("policy_reloaded", "gateway")
    assert (first.data["reason"], first.data["sha256"]) == ("startup", active["sha256"])
    (evaluated,) = [
        r.event
        for r in journal
        if r.event.intent_id == intent["id"] and str(r.event.event) == "policy_evaluated"
    ]
    assert evaluated.data["policy_sha256"] == active["sha256"]


async def test_connectors_status(gateway: Gateway) -> None:
    items = {
        c["name"]: c for c in (await gateway.operator.get("/admin/connectors")).json()["items"]
    }

    assert set(items) == {"bank", "crm"}
    bank = items["bank"]
    assert (bank["healthy"], bank["demo_controls"], bank["chaos_mode"]) == (True, True, "none")
    assert bank["resources"] == [
        {
            "name": "accounts",
            "description": "Счета",
            "agent_fields": ["id", "name", "status"],
            "untrusted_fields": [],
        }
    ]
    assert {a["name"] for a in bank["actions"]} == {
        "bank.transfer",
        "bank.set_daily_limit",
        "bank.close_account",
    }
    assert items["crm"]["resources"] == [
        {
            "name": "customers",
            "description": "Клиенты",
            "agent_fields": ["deleted_at", "id", "name", "notes", "tier"],
            "untrusted_fields": ["name", "notes"],
        }
    ]

    gateway.plugs["crm"].connected = False
    items = {
        c["name"]: c for c in (await gateway.operator.get("/admin/connectors")).json()["items"]
    }
    assert (items["crm"]["healthy"], items["crm"]["chaos_mode"]) == (False, None)
    assert items["bank"]["healthy"]


async def test_failing_system_is_unhealthy_on_every_screen(gateway: Gateway) -> None:
    await gateway.operator.post("/admin/chaos/bank", json={"mode": "error_500"})

    connectors = (await gateway.operator.get("/admin/connectors")).json()["items"]
    resources = (await gateway.operator.get("/admin/summary")).json()["resources"]

    shown = {c["name"]: (c["healthy"], c["error"]) for c in connectors}
    assert shown["crm"] == (True, None)
    assert shown["bank"][0] is False
    assert {r["connector"]: r["error"] for r in resources} == {
        name: error for name, (_, error) in shown.items()
    }


async def test_chaos_and_reset(gateway: Gateway) -> None:
    initial = await gateway.mock_state(gateway.bank)
    body = (await gateway.preview("bank.transfer", TRANSFER)).json()
    await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", TRANSFER)
    assert await gateway.mock_state(gateway.bank) != initial

    set_chaos = await gateway.operator.post("/admin/chaos/bank", json={"mode": "error_500"})
    assert set_chaos.json() == {"connector": "bank", "mode": "error_500"}
    denied = (await gateway.preview("bank.transfer", TRANSFER)).json()
    assert denied["intent"]["status"] == "denied"

    reset = (await gateway.operator.post("/admin/reset")).json()
    assert reset["items"] == [
        {"connector": "bank", "ok": True, "error": None},
        {"connector": "crm", "ok": True, "error": None},
    ]
    items = (await gateway.operator.get("/admin/connectors")).json()["items"]
    assert {c["chaos_mode"] for c in items} == {"none"}
    assert await gateway.mock_state(gateway.bank) == initial
    demo = {
        str(r.event.event): r.event
        for r in await gateway.audit()
        if str(r.event.event) in {"chaos_changed", "demo_reset"}
    }
    assert demo["chaos_changed"].data == {"connector": "bank", "mode": "error_500", "ok": True}
    assert demo["demo_reset"].data == {
        "results": [{"connector": "bank", "error": None}, {"connector": "crm", "error": None}],
        "limits_reset": ["bank", "crm"],
    }
    assert {e.actor for e in demo.values()} == {"web:admin"}

    unknown = await gateway.operator.post("/admin/chaos/ledger", json={"mode": "none"})
    assert (unknown.status_code, code(unknown)) == (404, "connector_not_found")
    invalid = await gateway.operator.post("/admin/chaos/bank", json={"mode": "meltdown"})
    assert invalid.status_code == 422


async def test_failed_chaos_change_is_audited(gateway: Gateway) -> None:
    gateway.plugs["bank"].connected = False
    response = await gateway.operator.post("/admin/chaos/bank", json={"mode": "timeout"})

    assert (response.status_code, code(response)) == (502, "connector_unavailable")
    record = next(r.event for r in await gateway.audit() if str(r.event.event) == "chaos_changed")
    assert record.data == {
        "connector": "bank",
        "mode": "timeout",
        "ok": False,
        "error": "connector_unavailable",
    }


async def test_reset_reports_unreachable_target(gateway: Gateway) -> None:
    gateway.plugs["crm"].connected = False
    items = (await gateway.operator.post("/admin/reset")).json()["items"]
    assert items[1] == {"connector": "crm", "ok": False, "error": "connector_unavailable"}


async def test_demo_controls_need_demo_mode(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(demo_mode=False)

    for path, body in (("/admin/chaos/bank", {"mode": "timeout"}), ("/admin/reset", None)):
        response = await gateway.operator.post(path, json=body)
        assert (response.status_code, code(response)) == (403, "demo_mode_disabled")
    items = (await gateway.operator.get("/admin/connectors")).json()["items"]
    assert {(c["demo_controls"], c["chaos_mode"]) for c in items} == {(False, None)}
    assert await gateway.events() == []


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_api_docs_are_hidden_outside_demo(make_gateway: GatewayFactory, path: str) -> None:
    hidden = await make_gateway(demo_mode=False)
    shown = await make_gateway()

    assert (await hidden.operator.get(path)).status_code == 404
    assert (await shown.operator.get(path)).status_code == 200


async def test_summary(gateway: Gateway) -> None:
    await pending(gateway)
    await gateway.preview("bank.close_account", {"account": "ACC-1003"})

    summary = (await gateway.operator.get("/admin/summary")).json()

    counters = summary["counters"]
    assert counters["agent_requests"] == 2
    assert counters["intents"]["pending_approval"] == 1
    assert counters["intents"]["rolled_back"] == 0
    assert counters["operations"]["executed"] == 0
    assert summary["audit_valid"] is True
    assert summary["audit_checked"] == len(await gateway.journal())
    await gateway.preview("bank.transfer", TRANSFER)
    again = (await gateway.operator.get("/admin/summary")).json()
    assert (again["audit_valid"], again["audit_checked"]) == (True, len(await gateway.journal()))
    resources = {(r["connector"], r["resource"]): r for r in summary["resources"]}
    accounts = resources[("bank", "accounts")]["data"]["items"]
    assert {a["id"] for a in accounts} >= {"ACC-1001", "ACC-1002"}
    assert resources[("crm", "customers")]["data"]["items"]


async def test_summary_survives_unreachable_target(gateway: Gateway) -> None:
    gateway.plugs["crm"].connected = False
    summary = (await gateway.operator.get("/admin/summary")).json()
    resources = {r["connector"]: r for r in summary["resources"]}
    assert resources["crm"] == {
        "connector": "crm",
        "resource": "customers",
        "data": None,
        "error": "connector_unavailable",
    }
    assert resources["bank"]["error"] is None


async def test_summary_shows_approval_fatigue_signals(gateway: Gateway) -> None:
    empty = (await gateway.operator.get("/admin/summary")).json()["approvals"]
    assert empty == {
        "window_hours": 24,
        "decided": 0,
        "approved": 0,
        "rejected": 0,
        "approval_rate": None,
        "median_decision_seconds": None,
    }
    ids = []
    for _ in range(3):
        ids.append((await gateway.preview("bank.transfer", BIG_TRANSFER)).json()["intent"]["id"])
    for seconds, (intent_id, decision) in zip(
        (5, 15, 40), zip(ids, ("approve", "approve", "reject"), strict=True), strict=True
    ):
        gateway.clock.advance(seconds)
        await gateway.operator.post(f"/admin/intents/{intent_id}/{decision}")

    approvals = (await gateway.operator.get("/admin/summary")).json()["approvals"]

    assert approvals["decided"] == 3
    assert (approvals["approved"], approvals["rejected"]) == (2, 1)
    assert approvals["approval_rate"] == 0.667
    assert approvals["median_decision_seconds"] == 20.0


async def test_approval_stats_count_human_decisions_of_last_day(gateway: Gateway) -> None:
    auto = await gateway.preview("bank.transfer", TRANSFER)
    assert auto.json()["intent"]["status"] == "approved"
    intent_id = (await gateway.preview("bank.transfer", BIG_TRANSFER)).json()["intent"]["id"]
    await gateway.operator.post(f"/admin/intents/{intent_id}/approve")

    async def decided() -> int:
        response = await gateway.operator.get("/admin/summary")
        count: int = response.json()["approvals"]["decided"]
        return count

    assert await decided() == 1
    gateway.clock.advance(24 * 3600)
    assert await decided() == 1
    gateway.clock.advance(1)
    assert await decided() == 0


async def test_openapi_names_enums_for_the_dashboard(gateway: Gateway) -> None:
    schemas = (await gateway.client.get("/openapi.json")).json()["components"]["schemas"]

    for name in (
        "AuditEventType",
        "Effect",
        "Simulation",
        "Reversibility",
        "RiskLevel",
        "Operator",
        "ChaosMode",
        "IntentStatus",
        "OperationStatus",
        "CompensationView",
    ):
        assert name in schemas, name
    assert schemas["AuditEventView"]["properties"]["event"] == {
        "$ref": "#/components/schemas/AuditEventType"
    }
