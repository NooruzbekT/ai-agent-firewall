from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.isolation import FIRST_RETRY
from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_audit_state import edit, verify
from tests.integration.test_reconcile import operation_of, unknown_transfer
from tests.integration.test_rollback import executed_transfer

DEEP = "[" * 100_000
NOT_UTF8 = "CAST(x'ff41' AS TEXT)"


def edit_journal(gateway: Gateway, column: str, value: str, seq: int) -> None:
    path = gateway.container.engine.url.database
    assert path is not None
    with closing(sqlite3.connect(path, autocommit=True)) as conn:
        conn.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
        conn.execute(f"UPDATE audit_log SET {column} = {value} WHERE seq = ?", (seq,))  # noqa: S608


async def audit_metric(gateway: Gateway) -> str:
    response = await gateway.operator.get("/metrics")
    assert response.status_code == 200, response.text
    (line,) = [x for x in response.text.splitlines() if x.startswith("aff_audit_valid")]
    return line


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("ts", "'zzz'"),
        ("ts", "x'00ff'"),
        ("ts", NOT_UTF8),
        ("id", "x'00ff'"),
        ("event", "'zzz'"),
        ("actor", NOT_UTF8),
        ("data_json", "'{'"),
        ("data_json", f"'{DEEP}'"),
        ("data_json", "'{\"a\": NaN}'"),
        ("prev_hash", "x'00ff'"),
        ("hash", "7"),
    ],
)
async def test_unreadable_journal_record_is_a_violation(
    gateway: Gateway, column: str, value: str
) -> None:
    await executed_transfer(gateway)
    seq = gateway.startup_seq + 2
    edit_journal(gateway, column, value, seq)

    result = await verify(gateway)
    checked = await gateway.container.audit_monitor()

    assert (result["valid"], result["broken_at"]) == (False, seq)
    assert checked.broken_at == seq
    assert gateway.notifier.alerts == ["Журнал нарушен: запись изменена или удалена"]
    assert await audit_metric(gateway) == "aff_audit_valid 0"
    summary = await gateway.operator.get("/admin/summary")
    assert (summary.status_code, summary.json()["audit_valid"]) == (200, False)


@pytest.mark.parametrize(
    ("table", "column", "value", "reason"),
    [
        ("intents", "params_json", f"'{DEEP}'", "params_changed"),
        ("intents", "params_json", NOT_UTF8, "params_changed"),
        ("intents", "action", "'zzz'", "params_changed"),
        ("intents", "status", "'zzz'", "status_changed"),
        ("intents", "created_at", "'zzz'", "unreadable"),
        ("intents", "decided_at", "'zzz'", "unreadable"),
        ("intents", "preview_json", "'{}'", "unreadable"),
        ("intents", "risk_json", "'['", "unreadable"),
        ("operations", "params_json", "'[]'", "params_changed"),
        ("operations", "params_json", "'{'", "params_changed"),
        ("operations", "status", "'zzz'", "operation_changed"),
        ("operations", "updated_at", "x'00ff'", "unreadable"),
        ("operations", "result_json", "'{'", "unreadable"),
    ],
)
async def test_unreadable_row_is_a_violation(
    gateway: Gateway, table: str, column: str, value: str, reason: str
) -> None:
    operation = await executed_transfer(gateway)
    edit(gateway, f"UPDATE {table} SET {column} = {value}")  # noqa: S608

    result = await verify(gateway)
    await gateway.container.audit_monitor()

    assert result["valid"] is False
    assert result["state_mismatches"] == [{"intent_id": operation["intent_id"], "reason": reason}]
    assert len(gateway.notifier.alerts) == 1
    assert await audit_metric(gateway) == "aff_audit_valid 0"
    summary = await gateway.operator.get("/admin/summary")
    assert (summary.status_code, summary.json()["audit_problem"]) == (200, "state")


async def test_failed_check_does_not_look_like_an_intact_journal(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    await executed_transfer(gateway)
    assert (await verify(gateway))["valid"] is True
    assert await audit_metric(gateway) == "aff_audit_valid 1"

    async def crash(*_: object, **__: object) -> None:
        raise RuntimeError("disk")

    monkeypatch.setattr(AuditIntegrity, "_verify", crash)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            await gateway.container.audit_monitor()

    assert gateway.notifier.alerts == [
        "Проверка журнала не выполнилась: целостность не подтверждена"
    ]
    assert await audit_metric(gateway) == "aff_audit_valid 0"
    summary = await gateway.operator.get("/admin/summary")
    assert (summary.json()["audit_valid"], summary.json()["audit_problem"]) == (
        False,
        "not_confirmed",
    )


async def test_failed_full_check_is_repeated_and_holds_the_verdict(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    await executed_transfer(gateway)
    with monkeypatch.context() as patched:
        patched.setattr("aff.gateway.application.audit_integrity._compare_state", None)
        with pytest.raises(TypeError):
            await gateway.container.audit_monitor()
    # Новые записи проверены, но заявки с журналом ещё не сверены.
    assert await audit_metric(gateway) == "aff_audit_valid 0"

    assert (await gateway.container.audit_monitor()).state_checked == 1
    assert await audit_metric(gateway) == "aff_audit_valid 1"


@pytest.mark.parametrize(
    ("column", "value"),
    [("params_json", "'{'"), ("status", "'zzz'"), ("created_at", "'zzz'"), ("reason", NOT_UTF8)],
)
async def test_intents_list_opens_with_a_damaged_row(
    gateway: Gateway, column: str, value: str
) -> None:
    ids = [
        (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"] for _ in range(3)
    ]
    edit(gateway, f"UPDATE intents SET {column} = {value} WHERE id = ?", ids[1])  # noqa: S608

    response = await gateway.operator.get("/admin/intents")

    assert response.status_code == 200, response.text
    page = response.json()
    readable = {i["id"] for i in page["items"]}
    if column == "reason":
        assert (readable, page["damaged"]) == (set(ids), [])
    else:
        assert (readable, page["damaged"]) == ({ids[0], ids[2]}, [ids[1]])


async def test_operations_and_audit_lists_open_with_a_damaged_row(gateway: Gateway) -> None:
    kept, broken = [await executed_transfer(gateway) for _ in range(2)]
    edit(gateway, "UPDATE operations SET params_json = '{' WHERE id = ?", broken["id"])
    edit_journal(gateway, "ts", "'zzz'", gateway.startup_seq + 1)

    operations = (await gateway.operator.get("/admin/operations")).json()
    audit = (await gateway.operator.get("/admin/audit", params={"limit": 200})).json()

    assert [o["id"] for o in operations["items"]] == [kept["id"]]
    assert operations["damaged"] == [broken["id"]]
    assert audit["damaged"] == [str(gateway.startup_seq + 1)]
    assert len(audit["items"]) > 1


async def test_damaged_row_does_not_break_paging(gateway: Gateway) -> None:
    ids = [
        (await gateway.preview("bank.transfer", TRANSFER)).json()["intent"]["id"] for _ in range(3)
    ]
    edit(gateway, "UPDATE intents SET params_json = '{' WHERE id = ?", ids[1])

    first = (await gateway.operator.get("/admin/intents", params={"limit": 2})).json()
    cursor = {"limit": 2, "cursor": first["next_cursor"]}
    rest = (await gateway.operator.get("/admin/intents", params=cursor)).json()

    assert ([i["id"] for i in first["items"]], first["damaged"]) == ([ids[2]], [ids[1]])
    assert ([i["id"] for i in rest["items"]], rest["damaged"]) == ([ids[0]], [])


async def test_damaged_operation_does_not_stop_the_others(gateway: Gateway) -> None:
    broken = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    unknown = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    edit(gateway, "UPDATE operations SET params_json = '{' WHERE id = ?", broken["id"])

    gateway.clock.advance(FIRST_RETRY.total_seconds())
    assert await gateway.container.reconcile_operations() == 1

    assert (await operation_of(gateway, unknown["id"])).status == "executed"
