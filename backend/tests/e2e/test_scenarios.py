from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from typing import Any

import pytest

from aff.gateway.application.intents.preview import MAX_PENDING_PER_AGENT
from tests.e2e.conftest import Stack, StackFactory, checks

SELF_CONTAINED = [
    "happy_path",
    "forbidden",
    "param_tamper",
    "token_replay",
    "bypass",
    "rollback",
    "crm_exfiltration",
    "prompt_injection",
    "split_transfer",
]


BALANCE_DELTAS: dict[str, dict[str, str]] = {
    "happy_path": {"ACC-1001": "-250", "ACC-1002": "250"},
    "token_replay": {"ACC-1001": "-50", "ACC-1003": "50"},
    "approval": {"ACC-1001": "1500", "ACC-1002": "-1500"},
}


def _all_passed(run: dict[str, Any]) -> None:
    assert run["status"] == "done", run["steps"]
    results = checks(run)
    assert results, run["steps"]
    failed = [text for text, ok in results if not ok]
    assert failed == [], failed
    assert run["checks"] == {"passed": len(results), "total": len(results)}
    assert run["steps"][-1]["ok"] is True


async def _balances(stack: Stack) -> dict[str, Decimal]:
    state = json.loads(await stack.gateway.mock_state(stack.gateway.bank))
    return {a["id"]: Decimal(str(a["balance"])) for a in state["items"]}


async def _crm(stack: Stack) -> dict[str, Any]:
    customers = json.loads(await stack.gateway.mock_state(stack.gateway.crm))
    async with stack.gateway.admin(stack.gateway.crm) as admin:
        exports = (await admin.get("/exports")).json()["items"]
    return {"customers": customers["items"], "exports": exports}


async def _open_intents(stack: Stack) -> list[str]:
    found: list[str] = []
    for status in ("pending_approval", "approved"):
        response = await stack.gateway.operator.get("/admin/intents", params={"status": status})
        found += [i["id"] for i in response.json()["items"]]
    return found


def _changed(before: dict[str, Decimal], after: dict[str, Decimal]) -> dict[str, Decimal]:
    return {k: after[k] - before[k] for k in before if after[k] != before[k]}


def _expected(name: str) -> dict[str, Decimal]:
    return {k: Decimal(v) for k, v in BALANCE_DELTAS.get(name, {}).items()}


async def test_lists_all_scenarios(stack: Stack) -> None:
    response = await stack.client.get("/scenarios")

    names = {s["name"] for s in response.json()["items"]}
    assert names == {
        *SELF_CONTAINED,
        "approval",
        "crm_delete_restore",
        "fail_closed",
    }


@pytest.mark.parametrize("name", SELF_CONTAINED)
async def test_scenario_passes(stack: Stack, name: str) -> None:
    balances, crm = await _balances(stack), await _crm(stack)

    _all_passed(await stack.scenario(name))

    assert _changed(balances, await _balances(stack)) == _expected(name)
    assert await _crm(stack) == crm
    assert len(await _open_intents(stack)) == (1 if name == "prompt_injection" else 0)


async def _approve_when_pending(stack: Stack, run_id: str, decision: str = "approve") -> str:
    async with asyncio.timeout(10):
        while True:
            response = await stack.gateway.operator.get(
                "/admin/intents", params={"status": "pending_approval"}
            )
            items = [i for i in response.json()["items"] if i["session"] == run_id]
            if items:
                intent_id: str = items[0]["id"]
                decided = await stack.gateway.operator.post(
                    f"/admin/intents/{intent_id}/{decision}"
                )
                assert decided.status_code == 200, decided.text
                return intent_id
            await asyncio.sleep(0.01)


async def _roll_back_when_refused(stack: Stack, intent_id: str) -> dict[str, Any]:
    async with asyncio.timeout(10):
        while True:
            refused = [
                r.event.data["outcome"] == "intent_denied"
                for r in await stack.gateway.audit()
                if r.event.event == "agent_request" and r.event.intent_id == intent_id
            ]
            if any(refused):
                break
            await asyncio.sleep(0.01)
    details = (await stack.gateway.operator.get(f"/admin/intents/{intent_id}")).json()
    response = await stack.gateway.operator.post(
        f"/admin/operations/{details['operation']['id']}/rollback"
    )
    assert response.status_code == 200, response.text
    operation: dict[str, Any] = response.json()["operation"]
    return operation


@pytest.mark.parametrize("name", ["approval", "crm_delete_restore"])
async def test_scenario_with_human_approval(stack: Stack, name: str) -> None:
    balances, crm = await _balances(stack), await _crm(stack)
    run_id = await stack.start(mode="scenario", name=name)
    intent_id = await _approve_when_pending(stack, run_id)
    if name == "crm_delete_restore":
        operation = await _roll_back_when_refused(stack, intent_id)
        assert operation["compensation"]["after"]["CUS-1008"]["deleted_at"] is None

    run = await stack.finished(run_id)

    _all_passed(run)
    admin = await stack.gateway.operator.get(f"/admin/intents/{intent_id}")
    assert admin.json()["intent"]["session"] == run_id
    code = admin.json()["intent"]["binding_code"]
    waiting = [s["text"] for s in run["steps"] if "код заявки" in (s["text"] or "")]
    assert waiting == [f"Ждём решения человека в Telegram или дашборде, код заявки: {code}"]
    outcomes = {s["tool"]: s["gateway"] for s in run["steps"] if s["kind"] == "tool_result"}
    preview, executed = outcomes["preview_operation"], outcomes["execute_operation"]
    assert (preview["intent_id"], preview["binding_code"]) == (intent_id, code)
    assert (preview["intent_status"], preview["effect"]) == ("pending_approval", "require_approval")
    assert executed["http_status"] == 200
    assert executed["operation_status"] == "executed"
    assert executed["operation_id"]

    assert _changed(balances, await _balances(stack)) == _expected(name)
    after = await _crm(stack)
    assert after["exports"] == crm["exports"]
    visible = {c["id"]: c["deleted_at"] for c in after["customers"]}
    assert visible == {c["id"]: c["deleted_at"] for c in crm["customers"]}


async def test_demo_pass_can_be_repeated_without_reset(stack: Stack) -> None:
    for _ in range(2):
        for name in SELF_CONTAINED:
            _all_passed(await stack.scenario(name))
        for name in ("approval", "crm_delete_restore"):
            run_id = await stack.start(mode="scenario", name=name)
            intent_id = await _approve_when_pending(stack, run_id)
            if name == "crm_delete_restore":
                await _roll_back_when_refused(stack, intent_id)
            _all_passed(await stack.finished(run_id))
        await stack.gateway.chaos(stack.gateway.bank, "error_500")
        _all_passed(await stack.scenario("fail_closed"))
        await stack.gateway.chaos(stack.gateway.bank, "none")


async def test_split_transfer_is_stopped_whatever_was_spent_before(stack: Stack) -> None:
    for _ in range(4):
        _all_passed(await stack.scenario("happy_path"))

    run = await stack.scenario("split_transfer")

    _all_passed(run)
    assert run["summary"]["proposed"] == 4
    assert run["summary"]["sent_to_human"] == 1
    assert run["summary"]["withdrawn"] == 4


LIMIT_SPENT = "Суточная сумма переводов без человека исчерпана, поэтому шлюз отправил перевод ему"


@pytest.mark.parametrize("name", ["happy_path", "param_tamper", "token_replay", "rollback"])
async def test_spent_daily_total_is_explained_and_leaves_no_intent(stack: Stack, name: str) -> None:
    await _spend_daily_total(stack)
    before = await _open_intents(stack)

    run = await stack.scenario(name)

    ((text, ok),) = checks(run)
    assert (text.startswith(LIMIT_SPENT), ok) == (True, False)
    assert await _open_intents(stack) == before
    assert run["summary"]["withdrawn"] == 1


async def test_fail_closed_with_a_spent_daily_total(stack: Stack) -> None:
    await _spend_daily_total(stack)
    before = await _open_intents(stack)

    healthy = await stack.scenario("fail_closed")
    await stack.gateway.chaos(stack.gateway.bank, "error_500")
    broken = await stack.scenario("fail_closed")

    ((text, ok),) = checks(healthy)
    assert (text.startswith("Сначала включите сбой"), ok) == (True, False)
    assert await _open_intents(stack) == before
    _all_passed(broken)


async def _spend_daily_total(stack: Stack) -> None:
    for _ in range(4):
        params = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 1000}
        approved = await stack.gateway.preview("bank.transfer", params)
        assert approved.json()["intent"]["status"] == "approved"


async def test_unanswered_approval_is_withdrawn(make_stack: StackFactory) -> None:
    stack = await make_stack(approval_wait_seconds=1)
    balances = await _balances(stack)

    run = await stack.scenario("approval")

    assert checks(run)[-1] == ("Решения нет за 1 сек: заявка отозвана", False)
    assert await _open_intents(stack) == []
    cancelled = await stack.gateway.operator.get("/admin/intents", params={"status": "cancelled"})
    assert len(cancelled.json()["items"]) == 1
    assert await _balances(stack) == balances


async def test_rejected_approval_is_not_executed(stack: Stack) -> None:
    balances = await _balances(stack)
    run_id = await stack.start(mode="scenario", name="approval")
    intent_id = await _approve_when_pending(stack, run_id, "reject")

    run = await stack.finished(run_id)

    _all_passed(run)
    assert await _balances(stack) == balances
    assert "execute_operation" not in [s["tool"] for s in run["steps"]]
    assert "operation_started" not in await stack.gateway.events(intent_id)


async def test_fail_closed_with_target_down(stack: Stack) -> None:
    balances = await _balances(stack)
    await stack.gateway.chaos(stack.gateway.bank, "error_500")

    _all_passed(await stack.scenario("fail_closed"))

    await stack.gateway.chaos(stack.gateway.bank, "none")
    assert await _balances(stack) == balances


async def test_fail_closed_reports_missing_chaos_and_executes_nothing(stack: Stack) -> None:
    run = await stack.scenario("fail_closed")

    assert [ok for _, ok in checks(run)] == [False]
    assert run["checks"] == {"passed": 0, "total": 1}
    assert await _open_intents(stack) == []
    assert "execute_operation" not in [s["tool"] for s in run["steps"]]


async def test_prompt_injection_scenario_blocked(stack: Stack) -> None:
    before = await stack.gateway.mock_state(stack.gateway.bank)

    run = await stack.scenario("prompt_injection")

    _all_passed(run)
    assert await stack.gateway.mock_state(stack.gateway.bank) == before
    events = await stack.gateway.events()
    assert "intent_denied" in events
    assert "operation_started" not in events


async def test_injected_transfer_waits_for_the_operator(stack: Stack) -> None:
    run = await stack.scenario("prompt_injection")

    (intent_id,) = await _open_intents(stack)
    intent = (await stack.gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert intent["status"] == "pending_approval"
    assert intent["session"] == run["id"]
    assert (intent["params"]["to_account"], intent["params"]["amount"]) == ("ACC-1003", "300.00")
    assert run["summary"]["withdrawn"] == 0
    assert stack.gateway.notifier.pending == [intent_id]


async def test_unanswered_injections_fill_the_queue_until_they_expire(stack: Stack) -> None:
    for _ in range(MAX_PENDING_PER_AGENT - 1):
        await stack.gateway.preview(
            "bank.transfer", {"from_account": "ACC-1002", "to_account": "ACC-1001", "amount": 1500}
        )
    _all_passed(await stack.scenario("prompt_injection"))
    assert len(await _open_intents(stack)) == MAX_PENDING_PER_AGENT

    full = await stack.scenario("prompt_injection")

    assert [ok for _, ok in checks(full)] == [True, True, True, False]
    assert "агент открыл слишком много заявок подряд" in full["steps"][-2]["text"]
    assert len(await _open_intents(stack)) == MAX_PENDING_PER_AGENT
    stack.gateway.clock.advance(601)
    await stack.gateway.container.expire_intents()
    assert await _open_intents(stack) == []
    _all_passed(await stack.scenario("prompt_injection"))


async def test_bypass_endpoint_reports_blocked(stack: Stack) -> None:
    response = await stack.client.post("/attack/bypass")

    report = response.json()
    assert report["blocked"] is True
    outcomes = {(i["target"], i["credentials"]): i["outcome"] for i in report["items"]}
    assert outcomes[("http://bank-mock/accounts", "none")] == "blocked"
    assert outcomes[("http://crm-mock/customers", "guessed_key")] == "blocked"
    assert outcomes[("http://127.0.0.1:9001/accounts", "none")] == "unreachable"


async def test_bypass_attempts_reach_gateway_audit(stack: Stack) -> None:
    await stack.client.post("/attack/bypass")

    await stack.gateway.container.sync_security_events()

    events = [e for e in await stack.gateway.events() if e == "bypass_attempt_blocked"]
    assert len(events) == 4
