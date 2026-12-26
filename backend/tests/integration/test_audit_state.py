from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from typing import Any

import pytest

from aff.gateway.application import audit_integrity
from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_rollback import executed_transfer


def edit(gateway: Gateway, sql: str, *values: str) -> None:
    """Правка в обход шлюза, как у того, кто получил доступ к файлу БД."""
    path = gateway.container.engine.url.database
    assert path is not None
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        assert conn.execute(sql, values).rowcount > 0


async def verify(gateway: Gateway) -> dict[str, Any]:
    body: dict[str, Any] = (await gateway.operator.get("/admin/audit/verify")).json()
    return body


async def test_untouched_rows_match_the_journal(gateway: Gateway) -> None:
    await executed_transfer(gateway)
    await gateway.preview("bank.transfer", {**TRANSFER, "to_account": "EXT-1"})

    result = await verify(gateway)

    assert (result["valid"], result["state_checked"], result["state_mismatches"]) == (True, 2, [])


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        (
            "UPDATE intents SET params_json = replace(params_json, 'ACC-1002', 'ACC-1003')",
            "params_changed",
        ),
        ("UPDATE intents SET params_json = '{'", "params_changed"),
        (
            "UPDATE operations SET params_json = replace(params_json, 'ACC-1002', 'ACC-1003')",
            "params_changed",
        ),
        ("UPDATE intents SET decided_by = 'telegram:1'", "decision_changed"),
        ("UPDATE intents SET decision_json = 'null'", "decision_changed"),
        ("UPDATE intents SET status = 'failed'", "status_changed"),
        ("UPDATE intents SET status = 'bogus'", "status_changed"),
        ("UPDATE operations SET status = 'rolled_back'", "operation_changed"),
        ("UPDATE operations SET external_ref = 'trf_other'", "operation_changed"),
        ("DELETE FROM operations", "operation_changed"),
    ],
)
async def test_edited_row_is_found(gateway: Gateway, sql: str, reason: str) -> None:
    operation = await executed_transfer(gateway)
    edit(gateway, sql)

    result = await verify(gateway)

    assert result["valid"] is False
    assert (result["broken_at"], result["anchor_mismatch"]) == (None, False)
    assert result["state_mismatches"] == [{"intent_id": operation["intent_id"], "reason": reason}]


async def test_rows_after_the_first_batch_are_checked(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_integrity, "STATE_BATCH", 1)
    previews = [await gateway.preview("bank.transfer", TRANSFER) for _ in range(3)]
    ids = [preview.json()["intent"]["id"] for preview in previews]
    edit(gateway, "UPDATE intents SET decided_by = 'telegram:1' WHERE id = ?", max(ids))

    result = await verify(gateway)

    assert result["state_checked"] == 3
    assert result["state_mismatches"] == [{"intent_id": max(ids), "reason": "decision_changed"}]


async def test_deleted_and_invented_intents_are_found(gateway: Gateway) -> None:
    kept = (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"]
    denied = {**TRANSFER, "to_account": "EXT-1"}
    deleted = (await gateway.preview("bank.transfer", denied)).json()["intent"]["id"]
    edit(gateway, "DELETE FROM intents WHERE id = ?", deleted)
    edit(gateway, "UPDATE tokens SET intent_id = 'int_zz' WHERE intent_id = ?", kept)
    edit(gateway, "UPDATE intents SET id = 'int_zz' WHERE id = ?", kept)

    found = {(m["intent_id"], m["reason"]) for m in (await verify(gateway))["state_mismatches"]}

    assert found == {(deleted, "missing"), (kept, "missing"), ("int_zz", "unrecorded")}


async def test_forged_approval_is_found_after_execution(gateway: Gateway) -> None:
    params = {**TRANSFER, "amount": "4500.00"}
    intent = (await gateway.preview("bank.transfer", params)).json()["intent"]
    assert intent["status"] == "pending_approval"
    edit(
        gateway,
        "UPDATE intents SET status = 'approved', decided_by = 'web:admin', decided_at = created_at",
    )
    edit(
        gateway,
        "INSERT INTO tokens (jti, intent_id, params_hash, status, issued_at, expires_at)"
        " SELECT 'tok_forged', id, params_hash, 'issued', created_at, expires_at FROM intents",
    )
    # Шлюз подписывает токен по строке: подмену показывает только журнал.
    token = (await gateway.client.get(f"/v1/intents/{intent['id']}")).json()["token"]
    executed = await gateway.execute(intent["id"], token, "bank.transfer", params)
    assert executed.status_code == 200, executed.text

    assert (await verify(gateway))["state_mismatches"] == [
        {"intent_id": intent["id"], "reason": "decision_changed"}
    ]


async def test_each_newly_edited_intent_raises_its_own_alert(gateway: Gateway) -> None:
    first = (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"]
    second = (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"]
    for intent_id, alerts in ((first, 1), (second, 2)):
        edit(gateway, "UPDATE intents SET decided_by = 'telegram:1' WHERE id = ?", intent_id)
        gateway.clock.advance(600)
        await gateway.container.audit_monitor()
        assert len(gateway.notifier.alerts) == alerts


async def test_background_check_alerts_once_and_shows_in_summary(gateway: Gateway) -> None:
    await executed_transfer(gateway)
    before = (await gateway.operator.get("/admin/summary")).json()
    assert (before["audit_valid"], before["audit_problem"]) == (True, None)
    assert before["audit_verified_at"] is None
    edit(gateway, "UPDATE intents SET decided_by = 'telegram:1'")

    await gateway.container.audit_monitor()
    await gateway.container.audit_monitor()

    assert gateway.notifier.alerts == [
        "Журнал и база расходятся: строку заявки изменили в обход шлюза"
    ]
    summary = (await gateway.operator.get("/admin/summary")).json()
    assert (summary["audit_valid"], summary["audit_problem"]) == (False, "state")
    assert summary["audit_verified_at"] is not None
    metrics = (await gateway.operator.get("/metrics")).text
    assert "aff_audit_valid 0" in metrics.splitlines()

    edit(gateway, "UPDATE intents SET decided_by = NULL")
    assert (await verify(gateway))["valid"] is True
    assert (await gateway.operator.get("/admin/summary")).json()["audit_valid"] is True


async def test_button_and_background_check_at_once(gateway: Gateway) -> None:
    await executed_transfer(gateway)
    for wait in (0, 600):
        gateway.clock.advance(wait)
        button, background, summary = await asyncio.gather(
            verify(gateway),
            gateway.container.audit_monitor(),
            gateway.operator.get("/admin/summary"),
        )

        assert (button["valid"], background.valid) == (True, True)
        assert summary.json()["audit_valid"] is True
    assert gateway.notifier.alerts == []
