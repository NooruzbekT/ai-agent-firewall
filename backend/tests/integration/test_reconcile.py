from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from aff.gateway.application import retry as retry_module
from aff.gateway.application.dto import AgentContext, ExecuteCommand
from aff.gateway.application.intents.execute import ExecuteIntent
from aff.gateway.application.isolation import FIRST_RETRY
from aff.gateway.application.operations.outcome import apply_outcome
from aff.gateway.application.operations.rollback import RollbackOperation
from aff.gateway.domain.connectors import CompensationResult, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.ports.repositories import OperationFilter
from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_permissions import approved_transfer, balance, error_code
from tests.integration.test_rollback import (
    customer_tier,
    daily_limit,
    executed_transfer,
    freeze,
    lowered_limit,
    rollback,
    upgraded_customer,
)
from tests.support.mocks import API_KEYS

AMOUNT = Decimal(TRANSFER["amount"])
SMALL = {**TRANSFER, "amount": "100.00"}
LATE_SUCCESS = "Операция исполнена, хотя уже считалась закрытой: проверьте, не повторена ли она"
WINDOW_CLOSED = "Исход операции не подтверждён, автоматическая сверка остановлена"


class OutcomeLostError(Exception):
    pass


async def lose_outcome(*_: object) -> Operation:
    raise OutcomeLostError


async def unknown_transfer(gateway: Gateway, chaos: str = "error_500") -> dict[str, Any]:
    intent_id, token = await approved_transfer(gateway)
    await gateway.chaos(gateway.bank, chaos)
    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert response.status_code == 202, response.text
    operation: dict[str, Any] = response.json()["operation"]
    assert operation["status"] == "unknown"
    return operation


def past_stuck(gateway: Gateway) -> float:
    return gateway.container.settings.reconcile_stuck_after_seconds + 1


def past_window(gateway: Gateway) -> float:
    return gateway.container.settings.reconcile_max_age_seconds + 1


async def source_balance(gateway: Gateway) -> Decimal:
    return Decimal(await balance(gateway, "ACC-1001"))


async def operation_of(gateway: Gateway, operation_id: str) -> Operation:
    async with gateway.container.uow(read_only=True) as uow:
        operation = await uow.operations.get(operation_id)
    assert operation is not None
    return operation


async def unknown_events(gateway: Gateway, intent_id: str) -> list[dict[str, Any]]:
    return [
        dict(r.event.data)
        for r in await gateway.audit()
        if r.event.intent_id == intent_id and r.event.event == "operation_unknown"
    ]


async def last_event(gateway: Gateway, intent_id: str) -> dict[str, Any]:
    return [dict(r.event.data) for r in await gateway.audit() if r.event.intent_id == intent_id][-1]


async def reasons(gateway: Gateway, intent_id: str) -> list[object]:
    return [data.get("reason") for data in await unknown_events(gateway, intent_id)]


async def test_execute_timeout_becomes_unknown_then_reconciled(gateway: Gateway) -> None:
    gateway.bank.reconfigure(timeout_delay_seconds=3.0)
    source = await source_balance(gateway)
    # Под chaos timeout мок исполняет перевод и только потом задерживает ответ.
    operation = await unknown_transfer(gateway, chaos="timeout")
    await gateway.chaos(gateway.bank, "none")
    assert await source_balance(gateway) == source - AMOUNT

    assert await gateway.container.reconcile_operations() == 1

    reconciled = await operation_of(gateway, operation["id"])
    assert reconciled.status == "executed"
    assert reconciled.external_ref is not None
    assert await source_balance(gateway) == source - AMOUNT
    executed = [r for r in await gateway.audit() if r.event.event == "operation_executed"]
    assert executed[-1].event.data["reconciled"] is True
    # Повтор вернул ответ первой попытки, поэтому данных хватает для отката.
    assert (await rollback(gateway, operation["id"])).status_code == 200
    assert await source_balance(gateway) == source


async def test_unsent_request_is_executed_once_on_replay(gateway: Gateway) -> None:
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    assert await source_balance(gateway) == source

    assert await gateway.container.reconcile_operations() == 1
    assert await gateway.container.reconcile_operations() == 0

    assert (await operation_of(gateway, operation["id"])).status == "executed"
    assert await source_balance(gateway) == source - AMOUNT


async def test_unreachable_target_keeps_operation_unknown(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    gateway.plugs["bank"].connected = False

    assert await gateway.container.reconcile_operations() == 0

    assert (await operation_of(gateway, operation["id"])).status == "unknown"
    attempt = (await unknown_events(gateway, operation["intent_id"]))[-1]
    assert attempt == {"reason": "reconcile_inconclusive", "error": "connector_unavailable"}

    gateway.plugs["bank"].connected = True
    gateway.clock.advance(FIRST_RETRY.total_seconds())
    assert await gateway.container.reconcile_operations() == 1
    assert (await operation_of(gateway, operation["id"])).status == "executed"


async def test_gateway_refusal_on_replay_is_not_a_failure(gateway: Gateway) -> None:
    gateway.bank.reconfigure(timeout_delay_seconds=3.0)
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway, chaos="timeout")
    await gateway.chaos(gateway.bank, "none")
    # Ключ шлюза отозван у цели: 401 ничего не говорит о переводе, который уже прошёл.
    gateway.bank.reconfigure(api_key="rotated-key")

    assert await gateway.container.reconcile_operations() == 0
    assert (await operation_of(gateway, operation["id"])).status == "unknown"

    gateway.bank.reconfigure(api_key=API_KEYS["bank"])
    gateway.clock.advance(FIRST_RETRY.total_seconds())
    assert await gateway.container.reconcile_operations() == 1
    assert (await operation_of(gateway, operation["id"])).status == "executed"
    assert await source_balance(gateway) == source - AMOUNT


async def test_business_rejection_on_replay_is_failed(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    async with gateway.admin(gateway.bank) as admin:
        assert (await admin.put("/accounts/ACC-1001/limit", json={"limit": "0.00"})).is_success

    assert await gateway.container.reconcile_operations() == 1

    assert (await operation_of(gateway, operation["id"])).status == "failed"
    intent = (await gateway.client.get(f"/v1/intents/{operation['intent_id']}")).json()["intent"]
    assert intent["status"] == "failed"


async def test_tightened_policy_blocks_replay(gateway: Gateway) -> None:
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    raw = gateway.policies_path.read_text(encoding="utf-8")
    frozen = raw.replace(
        "rules:\n", "rules:\n  - {id: freeze, action: bank.transfer, effect: deny}\n"
    )
    gateway.policies_path.write_text(frozen, encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200

    assert await gateway.container.reconcile_operations() == 0
    assert await gateway.container.reconcile_operations() == 0

    assert (await operation_of(gateway, operation["id"])).status == "unknown"
    assert await source_balance(gateway) == source
    blocked = [
        dict(r.event.data)
        for r in await gateway.audit()
        if r.event.intent_id == operation["intent_id"] and r.event.event == "policy_changed"
    ]
    assert blocked == [
        {"reason": "reconcile_replay", "effect": "deny", "matched_rules": ["freeze"]}
    ]
    assert len(gateway.notifier.alerts) == 1


async def test_loosened_policy_resumes_the_replay(gateway: Gateway) -> None:
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    original = gateway.policies_path.read_text(encoding="utf-8")
    await freeze(gateway, "bank.transfer")
    assert await gateway.container.reconcile_operations() == 0

    gateway.policies_path.write_text(original, encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200

    assert await gateway.container.reconcile_operations() == 1
    assert (await operation_of(gateway, operation["id"])).status == "executed"
    assert await source_balance(gateway) == source - AMOUNT


async def test_blocked_operation_does_not_take_a_replay_slot(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    preview = (await gateway.preview("bank.transfer", SMALL)).json()
    await gateway.chaos(gateway.bank, "error_500")
    reply = await gateway.execute(preview["intent"]["id"], preview["token"], "bank.transfer", SMALL)
    allowed = reply.json()["operation"]
    await gateway.chaos(gateway.bank, "none")
    await freeze(gateway, "bank.transfer", "conditions: [{field: amount, op: gte, value: 250}]")
    monkeypatch.setattr(gateway.container.reconcile_operations, "_replay_batch", 1)

    assert await gateway.container.reconcile_operations() == 1

    assert (await operation_of(gateway, blocked["id"])).status == "unknown"
    assert (await operation_of(gateway, allowed["id"])).status == "executed"


async def test_revoke_during_the_pass_stops_the_replay(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    first = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    second = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    reconcile = gateway.container.reconcile_operations
    replay = reconcile._replay

    async def revoked_meanwhile(operation: Operation, intent: Any) -> ExecutionResult:
        revoked = await gateway.operator.post(f"/admin/intents/{second['intent_id']}/revoke")
        assert revoked.status_code == 200, revoked.text
        return await replay(operation, intent)

    monkeypatch.setattr(reconcile, "_replay", revoked_meanwhile)

    assert await reconcile() == 1

    assert (await operation_of(gateway, first["id"])).status == "executed"
    assert (await operation_of(gateway, second["id"])).status == "unknown"
    assert await source_balance(gateway) == source - AMOUNT


async def test_window_counts_from_the_approval(gateway: Gateway) -> None:
    params = {**TRANSFER, "amount": "2000.00"}
    intent_id = (await gateway.preview("bank.transfer", params)).json()["intent"]["id"]
    gateway.clock.advance(gateway.container.settings.approval_ttl_seconds - 1)
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).is_success
    token = (await gateway.client.get(f"/v1/intents/{intent_id}")).json()["token"]
    await gateway.chaos(gateway.bank, "error_500")
    unknown = await gateway.execute(intent_id, token, "bank.transfer", params)
    await gateway.chaos(gateway.bank, "none")
    gateway.clock.advance(60)

    assert await gateway.container.reconcile_operations() == 1

    operation = await operation_of(gateway, unknown.json()["operation"]["id"])
    assert operation.status == "executed"


async def test_operation_of_a_missing_connector_waits_silently(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    before = await gateway.events()
    monkeypatch.setattr(gateway.container.registry, "find_action", lambda _: None)

    assert await gateway.container.reconcile_operations() == 0
    assert await gateway.events() == before

    monkeypatch.undo()
    assert await gateway.container.reconcile_operations() == 1
    assert (await operation_of(gateway, operation["id"])).status == "executed"


async def test_inconclusive_replay_does_not_touch_a_recorded_outcome(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")

    async def overtaken(*_: object) -> ExecutionResult:
        manual = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")
        assert manual.json()["operation"]["status"] == "executed"
        return ExecutionResult(ExecutionOutcome.UNKNOWN, error="upstream_indeterminate")

    monkeypatch.setattr(gateway.container.reconcile_operations, "_replay", overtaken)

    assert await gateway.container.reconcile_operations() == 0

    assert (await gateway.events(operation["intent_id"]))[-1] == "operation_executed"
    assert (await operation_of(gateway, operation["id"])).reconcile.attempts == 0


async def test_window_does_not_close_over_a_recorded_outcome(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    gateway.clock.advance(past_window(gateway))
    reconcile = gateway.container.reconcile_operations
    close = reconcile._close

    async def overtaken(stale: Operation, intent: Any) -> None:
        manual = await gateway.operator.post(f"/admin/operations/{stale.id}/reconcile")
        assert manual.json()["operation"]["status"] == "executed"
        await close(stale, intent)

    monkeypatch.setattr(reconcile, "_close", overtaken)

    await reconcile()

    assert (await gateway.events(operation["intent_id"]))[-1] == "operation_executed"
    assert gateway.notifier.alerts == []


async def test_revoke_stops_replays_but_not_operator(gateway: Gateway) -> None:
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")

    revoked = await gateway.operator.post(f"/admin/intents/{operation['intent_id']}/revoke")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["intent"]["status"] == "unknown"
    assert await gateway.container.reconcile_operations() == 0
    assert gateway.notifier.alerts == []
    gateway.clock.advance(past_window(gateway))
    assert await gateway.container.reconcile_operations() == 0
    assert await source_balance(gateway) == source
    # Остановка снимает повторы, но исход остаётся неподтверждённым.
    assert gateway.notifier.alerts == [WINDOW_CLOSED]
    assert await reasons(gateway, operation["intent_id"]) == [
        None,
        "reconcile_stopped",
        "reconcile_window_closed",
    ]

    manual = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")
    assert manual.json()["operation"]["status"] == "executed"


async def test_second_revoke_of_an_unknown_operation_changes_nothing(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    url = f"/admin/intents/{operation['intent_id']}/revoke"

    first, second = [await gateway.operator.post(url) for _ in range(2)]

    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json() == second.json()
    assert await reasons(gateway, operation["intent_id"]) == [None, "reconcile_stopped"]


async def test_stuck_executing_becomes_unknown_then_reconciled(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    intent_id, token = await approved_transfer(gateway)

    monkeypatch.setattr(gateway.container.execute_intent, "_finish", lose_outcome)
    with pytest.raises(OutcomeLostError):
        await gateway.container.execute_intent(
            AgentContext(agent_id="demo-agent"),
            ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER),
        )
    monkeypatch.undo()
    async with gateway.container.uow(read_only=True) as uow:
        stuck = await uow.operations.get_by_intent(intent_id)
    assert stuck is not None
    assert stuck.status == "executing"
    assert await source_balance(gateway) == source - AMOUNT

    gateway.clock.advance(past_stuck(gateway) - 2)
    assert await gateway.container.reconcile_operations() == 0
    assert (await operation_of(gateway, stuck.id)).status == "executing"

    gateway.clock.advance(2)
    assert await gateway.container.reconcile_operations() == 2

    assert (await operation_of(gateway, stuck.id)).status == "executed"
    assert await reasons(gateway, intent_id) == ["stuck_executing"]
    assert await source_balance(gateway) == source - AMOUNT


async def test_window_closes_with_one_alert_then_operator_reconciles(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    gateway.clock.advance(past_window(gateway))

    assert await gateway.container.reconcile_operations() == 0
    assert await gateway.container.reconcile_operations() == 0

    assert (await operation_of(gateway, operation["id"])).status == "unknown"
    assert len(gateway.notifier.alerts) == 1
    assert await reasons(gateway, operation["intent_id"]) == [None, "reconcile_window_closed"]

    response = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "executed"
    executed = [r for r in await gateway.audit() if r.event.event == "operation_executed"]
    assert executed[-1].event.actor == "web:admin"
    assert executed[-1].event.data["by"] == "web:admin"
    assert executed[-1].event.data["after"] == "window_closed"
    assert executed[-1].event.request_id == response.headers["X-Request-Id"]
    # Новой тревоги нет: исход видит в ответе тот, кто запустил сверку.
    assert gateway.notifier.alerts == [WINDOW_CLOSED]


async def test_inconclusive_manual_reconcile_is_accepted(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    gateway.plugs["bank"].connected = False

    response = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")

    assert response.status_code == 202
    assert response.json()["operation"]["status"] == "unknown"
    attempt = (await unknown_events(gateway, operation["intent_id"]))[-1]
    assert attempt == {
        "reason": "reconcile_inconclusive",
        "error": "connector_unavailable",
        "by": "web:admin",
    }


async def test_manual_reconcile_needs_unknown_operation(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)

    executed = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")
    missing = await gateway.operator.post("/admin/operations/op_missing/reconcile")

    assert (executed.status_code, error_code(executed)) == (409, "invalid_state")
    assert (missing.status_code, error_code(missing)) == (404, "operation_not_found")


async def test_interrupted_rollback_is_retryable_without_double_compensation(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    operation = await executed_transfer(gateway)

    monkeypatch.setattr(retry_module, "FINISH_DELAYS", ())
    monkeypatch.setattr(gateway.container.rollback_operation, "_record", lose_outcome)
    with pytest.raises(OutcomeLostError):
        await gateway.container.rollback_operation.for_admin(operation["id"], by="web:admin")
    monkeypatch.undo()
    assert await source_balance(gateway) == source
    assert (await operation_of(gateway, operation["id"])).status == "rolling_back"

    gateway.clock.advance(past_stuck(gateway))
    assert await gateway.container.reconcile_operations() == 1

    interrupted = await operation_of(gateway, operation["id"])
    assert interrupted.status == "rollback_failed"
    assert gateway.notifier.alerts == ["Откат прерван, нужен повтор"]

    retried = await rollback(gateway, operation["id"])

    assert retried.status_code == 200, retried.text
    assert retried.json()["operation"]["status"] == "rolled_back"
    assert await source_balance(gateway) == source


async def test_stopped_operations_do_not_take_replay_slots(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    stopped = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    revoked = await gateway.operator.post(f"/admin/intents/{stopped['intent_id']}/revoke")
    assert revoked.status_code == 200
    fresh = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    monkeypatch.setattr(gateway.container.reconcile_operations, "_replay_batch", 1)

    assert await gateway.container.reconcile_operations() == 1

    assert (await operation_of(gateway, stopped["id"])).status == "unknown"
    assert (await operation_of(gateway, fresh["id"])).status == "executed"
    assert await source_balance(gateway) == source - AMOUNT


async def test_replays_per_pass_are_still_bounded(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    second = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    monkeypatch.setattr(gateway.container.reconcile_operations, "_replay_batch", 1)

    assert await gateway.container.reconcile_operations() == 1
    assert (await operation_of(gateway, first["id"])).status == "executed"
    assert (await operation_of(gateway, second["id"])).status == "unknown"


async def test_revoke_of_stuck_execution_stops_its_replay(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    intent_id, token = await approved_transfer(gateway)

    async def unsent(*_: object) -> ExecutionResult:
        raise OutcomeLostError

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", unsent)
    with pytest.raises(OutcomeLostError):
        await gateway.container.execute_intent(
            AgentContext(agent_id="demo-agent"),
            ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER),
        )
    monkeypatch.undo()
    source = await source_balance(gateway)

    revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["intent"]["status"] == "executing"
    gateway.clock.advance(past_stuck(gateway))
    assert await gateway.container.reconcile_operations() == 1
    assert await source_balance(gateway) == source
    assert await reasons(gateway, intent_id) == ["reconcile_stopped", "stuck_executing"]


async def test_execute_keeps_outcome_written_by_reconcile(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    intent_id, token = await approved_transfer(gateway)
    call = ExecuteIntent._call_connector

    async def slow(authorized: Any) -> ExecutionResult:
        result = await call(authorized)
        gateway.clock.advance(past_stuck(gateway))
        assert await gateway.container.reconcile_operations() == 2
        return result

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", slow)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "executed"
    executed = [r for r in await gateway.audit() if r.event.event == "operation_executed"]
    assert [r.event.data.get("reconciled") for r in executed] == [True]
    assert await source_balance(gateway) == source - AMOUNT


async def test_late_refusal_does_not_override_replay(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    intent_id, token = await approved_transfer(gateway)
    call = ExecuteIntent._call_connector
    reconcile = gateway.container.reconcile_operations

    async def overtaken(authorized: Any) -> ExecutionResult:
        await call(authorized)
        gateway.clock.advance(past_stuck(gateway))
        assert await reconcile._mark_stuck_executing() == 1
        # Первая попытка пришла к цели, пока повтор сверки держал ключ.
        return ExecutionResult(
            ExecutionOutcome.FAILED, error="idempotency_key_in_use", refused=True
        )

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", overtaken)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 202, response.text
    assert response.json()["operation"]["status"] == "unknown"
    assert await reconcile() == 1
    operation_id = response.json()["operation"]["id"]
    assert (await operation_of(gateway, operation_id)).status == "executed"
    assert await source_balance(gateway) == source - AMOUNT
    events = await gateway.events(intent_id)
    assert "operation_failed" not in events
    assert events[-1] == "operation_executed"
    assert (await rollback(gateway, operation_id)).status_code == 200
    assert await source_balance(gateway) == source


async def test_rollback_success_recorded_after_reconcile_marked_it_failed(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    operation = await executed_transfer(gateway)
    compensate = RollbackOperation._compensate

    async def slow(started: Any) -> CompensationResult:
        result = await compensate(started)
        gateway.clock.advance(past_stuck(gateway))
        assert await gateway.container.reconcile_operations() == 1
        return result

    monkeypatch.setattr(gateway.container.rollback_operation, "_compensate", slow)

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "rolled_back"
    assert await source_balance(gateway) == source
    events = await gateway.events(operation["intent_id"])
    assert events[-2:] == ["rollback_failed", "rollback_completed"]


async def test_result_of_an_overtaken_rollback_changes_nothing(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    operation = await executed_transfer(gateway)
    service = gateway.container.rollback_operation
    compensate = RollbackOperation._compensate

    async def slow(_: Any) -> CompensationResult:
        gateway.clock.advance(past_stuck(gateway))
        assert await gateway.container.reconcile_operations() == 1
        monkeypatch.setattr(service, "_compensate", compensate)
        repeated = await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback")
        assert repeated.status_code == 200, repeated.text
        return CompensationResult(succeeded=False, error="already_reversed")

    monkeypatch.setattr(retry_module, "FINISH_DELAYS", ())
    monkeypatch.setattr(service, "_compensate", slow)

    response = await rollback(gateway, operation["id"])

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "rolled_back"
    assert (await gateway.events(operation["intent_id"]))[-1] == "rollback_completed"
    assert await source_balance(gateway) == source


async def test_restarted_rollback_is_not_taken_for_an_interrupted_one(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id = (await executed_transfer(gateway))["id"]
    async with gateway.container.uow() as uow:
        stuck = await uow.operations.get_for_update(operation_id)
        assert stuck is not None
        stuck.start_rollback(gateway.clock.now())
        await uow.operations.save(stuck)
        await uow.commit()
    gateway.clock.advance(past_stuck(gateway))
    reconcile = gateway.container.reconcile_operations
    candidates = reconcile._candidates

    async def restarted_meanwhile(flt: OperationFilter, limit: int | None = None) -> list[str]:
        found = await candidates(flt, limit)
        if operation_id in found:
            async with gateway.container.uow() as uow:
                current = await uow.operations.get_for_update(operation_id)
                assert current is not None
                current.mark_rollback_failed(gateway.clock.now(), {})
                current.start_rollback(gateway.clock.now())
                await uow.operations.save(current)
                await uow.commit()
        return found

    monkeypatch.setattr(reconcile, "_candidates", restarted_meanwhile)

    assert await reconcile() == 0
    assert (await operation_of(gateway, operation_id)).status == "rolling_back"


async def test_rollback_failure_after_reconcile_is_written_once(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = await executed_transfer(gateway)

    async def slow(_: Any) -> CompensationResult:
        gateway.clock.advance(past_stuck(gateway))
        assert await gateway.container.reconcile_operations() == 1
        return CompensationResult(succeeded=False, error="insufficient_funds")

    monkeypatch.setattr(gateway.container.rollback_operation, "_compensate", slow)

    response = await rollback(gateway, operation["id"])

    assert (response.status_code, error_code(response)) == (502, "upstream_error")
    events = await gateway.events(operation["intent_id"])
    assert events.count("rollback_failed") == 1
    assert (await operation_of(gateway, operation["id"])).status == "rollback_failed"
    assert gateway.notifier.alerts == ["Откат прерван, нужен повтор"]


@pytest.mark.parametrize("kind", ["limit", "crm"])
async def test_interrupted_conditional_rollback_is_retryable(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind == "limit":
        initial = await daily_limit(gateway)
        operation = await lowered_limit(gateway)
    else:
        initial = await customer_tier(gateway)
        operation = await upgraded_customer(gateway)

    monkeypatch.setattr(retry_module, "FINISH_DELAYS", ())
    monkeypatch.setattr(gateway.container.rollback_operation, "_record", lose_outcome)
    with pytest.raises(OutcomeLostError):
        await gateway.container.rollback_operation.for_admin(operation["id"], by="web:admin")
    monkeypatch.undo()
    gateway.clock.advance(past_stuck(gateway))
    assert await gateway.container.reconcile_operations() == 1

    # Компенсация уже дошла до цели: текущее значение равно прежнему, это не state_changed.
    retried = await rollback(gateway, operation["id"])

    assert retried.status_code == 200, retried.text
    assert retried.json()["operation"]["status"] == "rolled_back"
    current = await daily_limit(gateway) if kind == "limit" else await customer_tier(gateway)
    assert current == initial


async def test_target_rejection_is_kept_while_reconcile_waits(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    intent_id, token = await approved_transfer(gateway)
    reconcile = gateway.container.reconcile_operations

    async def rejected(_: Any) -> ExecutionResult:
        gateway.clock.advance(past_stuck(gateway))
        assert await reconcile._mark_stuck_executing() == 1
        return ExecutionResult(ExecutionOutcome.FAILED, error="insufficient_funds")

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", rejected)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert (response.status_code, error_code(response)) == (502, "upstream_error")
    operation = await operation_of(gateway, response.json()["error"]["details"]["operation_id"])
    assert operation.status == "failed"
    assert await reconcile() == 0
    assert await source_balance(gateway) == source


async def test_replay_that_executed_a_failed_operation_is_recorded_with_alert(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    reconcile = gateway.container.reconcile_operations
    replay = reconcile._replay

    async def overtaken(stale: Operation, intent: Any) -> ExecutionResult:
        result = await replay(stale, intent)
        # Пока повтор шёл, execute успел записать отказ первой попытки.
        async with gateway.container.uow() as uow:
            current = await uow.operations.get_for_update(stale.id)
            assert current is not None
            rejected = ExecutionResult(ExecutionOutcome.FAILED, error="insufficient_funds")
            apply_outcome(intent, current, rejected, gateway.clock.now())
            await uow.operations.save(current)
            await uow.intents.save(intent)
            await uow.commit()
        return result

    monkeypatch.setattr(reconcile, "_replay", overtaken)

    assert await reconcile() == 1

    assert await source_balance(gateway) == source - AMOUNT
    assert (await operation_of(gateway, operation["id"])).status == "executed"
    assert gateway.notifier.alerts == [LATE_SUCCESS]
    assert (await last_event(gateway, operation["intent_id"]))["after"] == "failed"
    assert (await rollback(gateway, operation["id"])).status_code == 200
    assert await source_balance(gateway) == source


async def test_answer_after_recorded_failure_is_recorded_with_alert(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await source_balance(gateway)
    intent_id, token = await approved_transfer(gateway)
    call = ExecuteIntent._call_connector
    reconcile = gateway.container.reconcile_operations

    async def rejected(*_: object) -> ExecutionResult:
        return ExecutionResult(ExecutionOutcome.FAILED, error="limit_exceeded")

    async def slow(authorized: Any) -> ExecutionResult:
        result = await call(authorized)
        gateway.clock.advance(past_stuck(gateway))
        assert await reconcile() == 2
        return result

    monkeypatch.setattr(reconcile, "_replay", rejected)
    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", slow)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert response.status_code == 200, response.text
    assert response.json()["operation"]["status"] == "executed"
    assert await source_balance(gateway) == source - AMOUNT
    assert (await gateway.events(intent_id))[-2:] == ["operation_failed", "operation_executed"]
    assert (await last_event(gateway, intent_id))["reason"] == "late_success"
    intent = (await gateway.operator.get(f"/admin/intents/{intent_id}")).json()["intent"]
    assert intent["status"] == "executed"
    assert gateway.notifier.alerts == [LATE_SUCCESS]


async def test_success_after_operator_stopped_the_operation_raises_alert(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    intent_id, token = await approved_transfer(gateway)
    call = ExecuteIntent._call_connector

    async def overtaken(authorized: Any) -> ExecutionResult:
        revoked = await gateway.operator.post(f"/admin/intents/{intent_id}/revoke")
        assert revoked.status_code == 200, revoked.text
        return await call(authorized)

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", overtaken)

    assert (await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)).status_code == 200

    assert (await last_event(gateway, intent_id))["after"] == "stopped"
    assert gateway.notifier.alerts == [LATE_SUCCESS]


async def test_replays_of_unreachable_target_slow_down(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    gateway.plugs["bank"].connected = False
    seconds = int(gateway.container.settings.reconcile_max_age_seconds)
    attempts = []

    for second in range(0, seconds, 10):
        before = len(await unknown_events(gateway, operation["intent_id"]))
        await gateway.container.reconcile_operations()
        if len(await unknown_events(gateway, operation["intent_id"])) > before:
            attempts.append(second)
        gateway.clock.advance(10)

    assert attempts == [0, 10, 30, 70, 150, 270, 390, 510]
    state = (await operation_of(gateway, operation["id"])).reconcile
    assert state.attempts == len(attempts)


async def test_closed_operations_do_not_hide_older_ones(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    second = await unknown_transfer(gateway)
    gateway.clock.advance(past_window(gateway))
    monkeypatch.setattr(gateway.container.reconcile_operations, "_batch", 1)

    for _ in range(2):
        await gateway.container.reconcile_operations()

    for operation in (first, second):
        state = (await operation_of(gateway, operation["id"])).reconcile
        assert state.closed_at is not None
    assert gateway.notifier.alerts == [WINDOW_CLOSED, WINDOW_CLOSED]


async def test_replays_continue_past_the_first_page(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    assert (await gateway.operator.post(f"/admin/intents/{stopped['intent_id']}/revoke")).is_success
    fresh = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    monkeypatch.setattr(gateway.container.reconcile_operations, "_batch", 1)

    assert await gateway.container.reconcile_operations() == 1

    assert (await operation_of(gateway, fresh["id"])).status == "executed"


async def test_stuck_execution_after_long_downtime_is_not_replayed(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    intent_id, token = await approved_transfer(gateway)

    async def unsent(*_: object) -> ExecutionResult:
        raise OutcomeLostError

    monkeypatch.setattr(gateway.container.execute_intent, "_call_connector", unsent)
    with pytest.raises(OutcomeLostError):
        await gateway.container.execute_intent(
            AgentContext(agent_id="demo-agent"),
            ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER),
        )
    monkeypatch.undo()
    source = await source_balance(gateway)
    # Шлюз стоял дольше окна: unknown появится только сейчас, а окно идёт от одобрения.
    gateway.clock.advance(past_window(gateway))

    assert await gateway.container.reconcile_operations() == 1

    assert await source_balance(gateway) == source
    assert await reasons(gateway, intent_id) == ["stuck_executing", "reconcile_window_closed"]
    assert gateway.notifier.alerts == [WINDOW_CLOSED]
