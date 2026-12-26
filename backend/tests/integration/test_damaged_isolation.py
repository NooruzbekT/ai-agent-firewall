from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import pytest

from aff.gateway.application.dto import AgentContext, ExecuteCommand
from aff.gateway.domain.connectors import ActionSpec, ExecutionResult
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import InvalidStateError, StorageBusyError
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonObject
from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_admin import pending
from tests.integration.test_audit_state import edit, verify
from tests.integration.test_damaged_rows import edit_journal
from tests.integration.test_permissions import approved_transfer, error_code
from tests.integration.test_reconcile import (
    WINDOW_CLOSED,
    OutcomeLostError,
    lose_outcome,
    past_stuck,
    past_window,
    unknown_transfer,
)
from tests.integration.test_rollback import executed_transfer

STATE_ALERT = "Журнал и база расходятся: строку заявки изменили в обход шлюза"

DAMAGE = [
    ("intents", "id", "params_json", "'{'"),
    ("intents", "id", "created_at", "'zzz'"),
    ("operations", "intent_id", "updated_at", "'2026-zzz'"),
    ("operations", "intent_id", "result_json", "'{'"),
]
# Строка читается, но противоречит операции или журналу.
CONTRADICTIONS = [
    ("intents", "id", "status", "'failed'"),
    ("intents", "id", "status", "'executed'"),
    ("intents", "id", "status", "'cancelled'"),
    ("audit_log", "intent_id", "data_json", "'{}'"),
    ("audit_log", "intent_id", "data_json", """'{"decision":{"effect":"zzz"}}'"""),
]


async def damage(gateway: Gateway, row: tuple[str, str, str, str], intent_id: str) -> None:
    table, key, column, value = row
    if table == "audit_log":
        (seq,) = [
            r.seq
            for r in await gateway.journal()
            if (r.event.intent_id, r.event.event) == (intent_id, "policy_evaluated")
        ]
        edit_journal(gateway, column, value, seq)
        return
    edit(gateway, f"UPDATE {table} SET {column} = {value} WHERE {key} = ?", intent_id)  # noqa: S608


async def stuck(gateway: Gateway) -> str:
    """Процесс упал между ответом цели и записью исхода."""
    intent_id, token = await approved_transfer(gateway)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(gateway.container.execute_intent, "_finish", lose_outcome)
        with pytest.raises(OutcomeLostError):
            await gateway.container.execute_intent(
                AgentContext(agent_id="demo-agent"),
                ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER),
            )
    return intent_id


async def interrupted_rollback(gateway: Gateway) -> str:
    operation = await executed_transfer(gateway)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(gateway.container.rollback_operation, "_finish", lose_outcome)
        with pytest.raises(OutcomeLostError):
            await gateway.container.rollback_operation.for_admin(operation["id"], by="web:admin")
    return str(operation["intent_id"])


async def unknown(gateway: Gateway) -> str:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    return str(operation["intent_id"])


async def status_of(gateway: Gateway, intent_id: str) -> str:
    async with gateway.container.uow(read_only=True) as uow:
        operation = await uow.operations.get_by_intent(intent_id)
    assert operation is not None
    return str(operation.status)


def count_requests(gateway: Gateway, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Ключи идемпотентности запросов на исполнение, ушедших в банк."""
    found = gateway.container.registry.find_action(ActionName.parse("bank.transfer"))
    assert found is not None
    connector, sent = found[0], []
    execute = connector.execute

    async def counted(spec: ActionSpec, params: JsonObject, key: str) -> ExecutionResult:
        sent.append(key)
        return await execute(spec, params, key)

    monkeypatch.setattr(connector, "execute", counted)
    return sent


@pytest.mark.parametrize("row", DAMAGE + CONTRADICTIONS, ids=lambda r: f"{r[0]}.{r[2]}={r[3]}")
@pytest.mark.parametrize(
    ("start", "wait", "outcome"),
    [
        (unknown, None, "executed"),
        (stuck, past_stuck, "executed"),
        (interrupted_rollback, past_stuck, "rollback_failed"),
    ],
    ids=["unknown", "stuck", "rollback"],
)
async def test_reconcile_passes_over_a_damaged_row(
    gateway: Gateway,
    start: Callable[[Gateway], Awaitable[str]],
    wait: Callable[[Gateway], float] | None,
    outcome: str,
    row: tuple[str, str, str, str],
) -> None:
    broken, healthy = await start(gateway), await start(gateway)
    gateway.clock.advance(wait(gateway) if wait else 1)
    await damage(gateway, row, broken)

    for _ in range(2):
        await gateway.container.reconcile_operations()

    assert await status_of(gateway, healthy) == outcome


@pytest.mark.parametrize("row", CONTRADICTIONS, ids=lambda r: f"{r[0]}.{r[2]}={r[3]}")
async def test_contradicting_operation_is_not_sent_to_the_target(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch, row: tuple[str, str, str, str]
) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    await damage(gateway, row, operation["intent_id"])
    sent = count_requests(gateway, monkeypatch)

    await gateway.container.reconcile_operations()
    answer = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")

    assert (answer.status_code, error_code(answer)) == (409, "record_damaged")
    assert sent == []

    gateway.clock.advance(past_window(gateway))
    await gateway.container.reconcile_operations()
    assert gateway.notifier.alerts == [WINDOW_CLOSED]


async def test_failure_after_the_answer_is_retried_with_a_growing_pause(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    healthy = await unknown(gateway)
    reconcile = gateway.container.reconcile_operations
    resolve = reconcile._resolve

    async def fail_one(operation_id: str, *args: Any, **kwargs: Any) -> Any:
        if operation_id == broken["id"]:
            raise RuntimeError("disk")
        return await resolve(operation_id, *args, **kwargs)

    monkeypatch.setattr(reconcile, "_resolve", fail_one)
    sent = count_requests(gateway, monkeypatch)
    for _ in range(24):
        await reconcile()
        gateway.clock.advance(3)

    assert await status_of(gateway, healthy) == "executed"
    # За 69 с: сразу, через 10 с и ещё через 20 с; следующий — через 40 с.
    assert sent.count(broken["intent_id"]) == 3


async def test_locked_database_ends_the_pass(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    await unknown(gateway)
    await unknown(gateway)
    asked: list[str] = []

    async def locked(operation_id: str) -> None:
        asked.append(operation_id)
        raise StorageBusyError

    monkeypatch.setattr(gateway.container.reconcile_operations, "_load", locked)
    with pytest.raises(StorageBusyError):
        await gateway.container.reconcile_operations()

    assert len(asked) == 1


async def test_window_closes_past_a_damaged_row(gateway: Gateway) -> None:
    broken, healthy = await unknown(gateway), await unknown(gateway)
    gateway.clock.advance(past_window(gateway))
    await damage(gateway, DAMAGE[0], broken)

    await gateway.container.reconcile_operations()

    assert gateway.notifier.alerts == [WINDOW_CLOSED]
    async with gateway.container.uow(read_only=True) as uow:
        closed = await uow.operations.get_by_intent(healthy)
    assert closed is not None
    assert closed.reconcile.closed_at is not None


async def test_unreadable_journal_record_stops_only_its_operation(gateway: Gateway) -> None:
    broken, healthy = await unknown(gateway), await unknown(gateway)
    records = [r for r in await gateway.journal() if r.event.intent_id == broken]
    edit_journal(gateway, "data_json", "'{'", records[1].seq)

    assert await gateway.container.reconcile_operations() == 1

    assert await status_of(gateway, healthy) == "executed"


async def test_damaged_row_raises_one_alert(gateway: Gateway) -> None:
    broken = await unknown(gateway)
    await damage(gateway, DAMAGE[1], broken)

    for _ in range(3):
        await gateway.container.reconcile_operations()
        await gateway.container.expire_intents()
        await gateway.container.audit_monitor()
        gateway.clock.advance(3600)

    assert gateway.notifier.alerts == [STATE_ALERT]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE intents SET params_json = '{' WHERE id = ?",
        "UPDATE intents SET created_at = 'zzz' WHERE id = ?",
        "UPDATE tokens SET issued_at = 'zzz' WHERE intent_id = ?",
        "UPDATE tokens SET status = 'zzz' WHERE intent_id = ?",
    ],
)
async def test_damaged_rows_do_not_stop_the_expiry(gateway: Gateway, sql: str) -> None:
    # Проход идёт от новых заявок к старым.
    healthy, _ = await approved_transfer(gateway)
    waiting = await pending(gateway)
    broken, _ = await approved_transfer(gateway)
    gateway.clock.advance(601)
    edit(gateway, sql, broken)

    assert await gateway.container.expire_intents() == 2
    assert await gateway.container.expire_intents() == 0

    for intent_id in (healthy, waiting):
        shown = await gateway.operator.get(f"/admin/intents/{intent_id}")
        assert shown.json()["intent"]["status"] == "expired"
    mismatches = (await verify(gateway))["state_mismatches"]
    assert [m["intent_id"] for m in mismatches] == [broken]


async def test_failed_expiry_of_one_intent_does_not_stop_the_rest(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    healthy = await pending(gateway)
    broken = await pending(gateway)
    gateway.clock.advance(601)
    expire = Intent.expire

    def fail_one(intent: Intent, at: datetime) -> None:
        if intent.id == broken:
            raise InvalidStateError
        expire(intent, at)

    monkeypatch.setattr(Intent, "expire", fail_one)

    assert await gateway.container.expire_intents() == 1
    shown = await gateway.operator.get(f"/admin/intents/{healthy}")
    assert shown.json()["intent"]["status"] == "expired"


async def test_damaged_intent_is_an_api_error_with_a_code(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)
    await damage(gateway, DAMAGE[1], intent_id)

    answers = [
        await gateway.operator.get(f"/admin/intents/{intent_id}"),
        await gateway.operator.post(f"/admin/intents/{intent_id}/approve"),
        await gateway.operator.post(f"/admin/intents/{intent_id}/reject"),
        await gateway.operator.post(f"/admin/intents/{intent_id}/revoke"),
        await gateway.client.get(f"/v1/intents/{intent_id}"),
        await gateway.client.post(f"/v1/intents/{intent_id}/cancel"),
        await gateway.execute(intent_id, token, "bank.transfer", TRANSFER),
    ]

    assert [(a.status_code, error_code(a)) for a in answers] == [(409, "record_damaged")] * 7
    details = answers[0].json()["error"]["details"]
    assert details == {"record": "intent", "id": intent_id}
    calls = [r.event.data for r in await gateway.audit() if r.event.event == "agent_request"]
    assert [c["outcome"] for c in calls[-3:]] == ["record_damaged"] * 3


async def test_damaged_operation_is_an_api_error_with_a_code(gateway: Gateway) -> None:
    operation = await executed_transfer(gateway)
    await damage(gateway, DAMAGE[3], operation["intent_id"])

    answers = [
        await gateway.operator.get(f"/admin/intents/{operation['intent_id']}"),
        await gateway.operator.post(f"/admin/operations/{operation['id']}/rollback"),
        await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile"),
        await gateway.client.post(f"/v1/operations/{operation['id']}/rollback"),
    ]

    assert [(a.status_code, error_code(a)) for a in answers] == [(409, "record_damaged")] * 4
    assert answers[0].json()["error"]["details"] == {"record": "operation", "id": operation["id"]}
    calls = [r.event.data for r in await gateway.audit() if r.event.event == "agent_request"]
    assert (calls[-1]["endpoint"], calls[-1]["outcome"]) == ("rollback", "record_damaged")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE intents SET params_json = '{'",
        "UPDATE intents SET decision_json = '{'",
        "UPDATE operations SET params_json = '{'",
    ],
)
async def test_damaged_history_does_not_block_new_requests(gateway: Gateway, sql: str) -> None:
    await executed_transfer(gateway)
    withdrawn = await pending(gateway)
    await gateway.client.post(f"/v1/intents/{withdrawn}/cancel")
    edit(gateway, sql)

    small = await gateway.preview("bank.transfer", TRANSFER)
    large = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "2000.00"})

    assert (small.status_code, large.status_code) == (200, 200)
    assert small.json()["intent"]["status"] == "approved"
    assert large.json()["intent"]["status"] == "pending_approval"
