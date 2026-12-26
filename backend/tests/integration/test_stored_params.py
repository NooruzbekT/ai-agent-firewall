from __future__ import annotations

import pytest

from aff.gateway.application.isolation import FIRST_RETRY
from tests.integration.conftest import TRANSFER, Gateway
from tests.integration.test_audit_state import edit, verify
from tests.integration.test_permissions import approved_transfer, error_code
from tests.integration.test_reconcile import operation_of, unknown_transfer

SWAP_AMOUNT = "UPDATE intents SET params_json = replace(params_json, '250.00', '999.00')"
SWAP_RECIPIENT = "UPDATE intents SET params_json = replace(params_json, 'ACC-1002', 'ACC-9999')"
STOPPED = "Повтор операции остановлен: параметры в базе не те, что были разрешены"


@pytest.mark.parametrize("swap", [SWAP_AMOUNT, SWAP_RECIPIENT])
@pytest.mark.parametrize("hash_too", [False, True])
async def test_params_swapped_in_the_database_are_not_executed(
    gateway: Gateway, swap: str, hash_too: bool
) -> None:
    intent_id, token = await approved_transfer(gateway)
    before = await gateway.mock_state(gateway.bank)
    edit(gateway, swap)
    if hash_too:
        edit(gateway, "UPDATE intents SET params_hash = ?", "0" * 64)

    response = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)

    assert (response.status_code, error_code(response)) == (409, "params_mismatch")
    assert await gateway.mock_state(gateway.bank) == before
    (record,) = [r.event for r in await gateway.audit() if r.event.event == "params_mismatch"]
    assert (record.intent_id, record.data["stored"]) == (intent_id, True)
    retried = await gateway.execute(intent_id, token, "bank.transfer", TRANSFER)
    assert error_code(retried) == "token_revoked"
    assert (await verify(gateway))["state_mismatches"] == [
        {"intent_id": intent_id, "reason": "params_changed"}
    ]


async def test_params_swapped_by_the_agent_are_told_apart(gateway: Gateway) -> None:
    intent_id, token = await approved_transfer(gateway)

    await gateway.execute(intent_id, token, "bank.transfer", {**TRANSFER, "amount": "9"})

    (record,) = [r.event for r in await gateway.audit() if r.event.event == "params_mismatch"]
    assert record.data["stored"] is False


async def test_swapped_params_are_not_replayed_by_reconcile(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    before = await gateway.mock_state(gateway.bank)
    edit(gateway, SWAP_RECIPIENT)
    edit(gateway, "UPDATE tokens SET params_hash = ?", "0" * 64)

    for _ in range(2):
        assert await gateway.container.reconcile_operations() == 0
        gateway.clock.advance(FIRST_RETRY.total_seconds())
    manual = await gateway.operator.post(f"/admin/operations/{operation['id']}/reconcile")

    assert (manual.status_code, error_code(manual)) == (409, "params_mismatch")
    assert await gateway.mock_state(gateway.bank) == before
    assert (await operation_of(gateway, operation["id"])).status == "unknown"
    assert gateway.notifier.alerts == [STOPPED]
    events = [r.event for r in await gateway.audit() if r.event.event == "params_mismatch"]
    assert [(e.actor, e.data["reason"]) for e in events] == [
        ("gateway", "reconcile_replay"),
        ("web:admin", "reconcile_replay"),
    ]


async def test_params_swapped_together_with_their_hash_are_not_replayed(gateway: Gateway) -> None:
    operation = await unknown_transfer(gateway)
    await gateway.chaos(gateway.bank, "none")
    before = await gateway.mock_state(gateway.bank)
    forged = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "999.00"})
    other = forged.json()["intent"]["id"]
    edit(
        gateway,
        "UPDATE intents SET (params_json, params_hash) ="
        " (SELECT params_json, params_hash FROM intents WHERE id = ?) WHERE id = ?",
        other,
        operation["intent_id"],
    )

    assert await gateway.container.reconcile_operations() == 0

    assert await gateway.mock_state(gateway.bank) == before
