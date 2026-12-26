from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest

from aff.gateway.application.policies import mark_pending_reset, mark_spending_reset
from aff.gateway.domain.ports.repositories import SpendingFilter
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.infrastructure.db.migrate import upgrade
from aff.gateway.infrastructure.db.session import create_engine
from aff.gateway.infrastructure.db.uow import SqlUnitOfWorkFactory
from tests.fakes.system import DEFAULT_NOW
from tests.fakes.uow import TEST_AUDIT_CHAIN, InMemoryUnitOfWorkFactory
from tests.integration.conftest import TRANSFER, Gateway, GatewayFactory
from tests.integration.test_repositories import make_intent

THOUSAND = {**TRANSFER, "amount": "1000.00"}
LARGE = {**TRANSFER, "amount": "5000.00"}
DAILY = "transfer-daily-total-needs-human"
OVER = (
    "Переводы агента без человека за 24 часа: "
    "уже 4 000, эта операция доведёт до 5 000 при лимите 4 000"
)
RENAME = {"customer_id": "CUS-1001", "tier": "gold"}


async def preview(gateway: Gateway, params: dict[str, Any] = THOUSAND) -> dict[str, Any]:
    response = await gateway.preview("bank.transfer", params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def allowed(gateway: Gateway, times: int) -> list[dict[str, Any]]:
    bodies = [await preview(gateway) for _ in range(times)]
    assert [b["intent"]["status"] for b in bodies] == ["approved"] * times
    return bodies


async def execute(gateway: Gateway, body: dict[str, Any]) -> httpx2.Response:
    return await gateway.execute(body["intent"]["id"], body["token"], "bank.transfer", THOUSAND)


async def approve(gateway: Gateway, body: dict[str, Any]) -> httpx2.Response:
    return await gateway.operator.post(f"/admin/intents/{body['intent']['id']}/approve")


async def next_status(gateway: Gateway) -> str:
    return str((await preview(gateway))["intent"]["status"])


async def set_policy(gateway: Gateway, rules: str) -> None:
    text = f"rules:\n  - {{id: open, action: bank.transfer, effect: allow}}\n{rules}"
    gateway.policies_path.write_text(text, encoding="utf-8")
    reloaded = await gateway.operator.post("/admin/policies/reload")
    assert reloaded.status_code == 200, reloaded.text


async def test_split_transfer_reaches_a_human(gateway: Gateway) -> None:
    for body in await allowed(gateway, 4):
        assert (await execute(gateway, body)).status_code == 200

    fifth = await preview(gateway)

    assert (fifth["intent"]["status"], fifth["token"]) == ("pending_approval", None)
    decision = fifth["intent"]["decision"]
    assert (decision["matched_rules"], decision["reasons"]) == ([DAILY], [OVER])
    shown = await gateway.operator.get(f"/admin/intents/{fifth['intent']['id']}")
    assert shown.json()["intent"]["decision"]["reasons"] == [OVER]


async def test_issued_permissions_count_before_they_are_used(gateway: Gateway) -> None:
    await allowed(gateway, 4)
    assert await next_status(gateway) == "pending_approval"


async def test_parallel_requests_share_one_limit(gateway: Gateway) -> None:
    await allowed(gateway, 3)

    bodies = await asyncio.gather(*(preview(gateway) for _ in range(5)))

    statuses = sorted(b["intent"]["status"] for b in bodies)
    assert statuses == ["approved", *["pending_approval"] * 4]


async def test_unused_and_withdrawn_permissions_free_the_limit(gateway: Gateway) -> None:
    first, *_ = await allowed(gateway, 4)
    cancelled = await gateway.client.post(f"/v1/intents/{first['intent']['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    await allowed(gateway, 1)
    assert await next_status(gateway) == "pending_approval"

    # Срок токенов вышел, но очистка их ещё не закрыла.
    gateway.clock.advance(121)
    await allowed(gateway, 4)


async def test_window_slides(gateway: Gateway) -> None:
    for body in await allowed(gateway, 4):
        assert (await execute(gateway, body)).status_code == 200
    gateway.clock.advance(24 * 3600 - 1)
    assert await next_status(gateway) == "pending_approval"
    gateway.clock.advance(1)
    await allowed(gateway, 1)


async def test_rollback_does_not_return_the_limit(gateway: Gateway) -> None:
    for body in await allowed(gateway, 4):
        operation = (await execute(gateway, body)).json()["operation"]
        undone = await gateway.client.post(f"/v1/operations/{operation['id']}/rollback")
        assert undone.status_code == 200, undone.text

    assert await next_status(gateway) == "pending_approval"


async def test_unknown_outcome_counts_and_refusal_does_not(gateway: Gateway) -> None:
    unknown, failed, *_ = await allowed(gateway, 4)
    await gateway.chaos(gateway.bank, "error_500")
    assert (await execute(gateway, unknown)).status_code == 202
    await gateway.chaos(gateway.bank, "none")
    assert await next_status(gateway) == "pending_approval"

    gateway.plugs["bank"].connected = False
    assert (await execute(gateway, failed)).status_code == 502
    gateway.plugs["bank"].connected = True
    await allowed(gateway, 1)
    assert await next_status(gateway) == "pending_approval"


async def test_human_approved_transfer_does_not_use_the_agent_limit(gateway: Gateway) -> None:
    big = await preview(gateway, {**TRANSFER, "amount": "3000.00"})
    assert (await approve(gateway, big)).status_code == 200

    await allowed(gateway, 4)


async def test_operation_is_not_counted_against_itself(gateway: Gateway) -> None:
    bodies = await allowed(gateway, 4)
    for body in bodies:
        assert (await execute(gateway, body)).status_code == 200
    over = await preview(gateway)
    assert (await approve(gateway, over)).status_code == 200


async def test_lowered_limit_stops_issued_permissions(gateway: Gateway) -> None:
    first, *_ = await allowed(gateway, 4)
    raw = gateway.policies_path.read_text(encoding="utf-8")
    gateway.policies_path.write_text(raw.replace("max: 4000", "max: 3000"), encoding="utf-8")
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200

    refused = await execute(gateway, first)

    assert refused.status_code == 409
    error = refused.json()["error"]
    assert (error["code"], error["details"]["matched_rules"]) == ("policy_changed", [DAILY])


async def test_each_agent_has_its_own_limit(gateway: Gateway) -> None:
    await allowed(gateway, 4)
    async with gateway.other_agent() as other:
        response = await other.post(
            "/v1/intents/preview", json={"action": "bank.transfer", "params": THOUSAND}
        )
    assert response.json()["intent"]["status"] == "approved"


async def test_shared_limit_grouped_by_recipient(gateway: Gateway) -> None:
    await set_policy(
        gateway,
        "  - {id: cap, action: bank.transfer, effect: deny, limit: {field: amount, window: 1h,"
        " max: 1500, per_agent: false, group_by: [to_account]}}\n",
    )
    await allowed(gateway, 1)
    async with gateway.other_agent() as other:

        async def by_other(to: str) -> str:
            params = {**THOUSAND, "to_account": to}
            response = await other.post(
                "/v1/intents/preview", json={"action": "bank.transfer", "params": params}
            )
            return str(response.json()["intent"]["status"])

        assert await by_other("ACC-1002") == "denied"
        assert await by_other("ACC-1003") == "approved"


async def test_hard_limit_counts_what_a_human_approved(gateway: Gateway) -> None:
    await set_policy(
        gateway,
        "  - {id: ask, action: bank.transfer, effect: require_approval}\n"
        "  - {id: cap, action: bank.transfer, effect: deny,"
        " limit: {field: amount, window: 24h, max: 1500}}\n",
    )
    first, second = await preview(gateway), await preview(gateway)
    assert (await approve(gateway, first)).status_code == 200

    refused = await approve(gateway, second)

    assert refused.status_code == 409
    assert refused.json()["error"]["details"]["matched_rules"] == ["cap"]


async def test_operations_are_counted_without_a_field(gateway: Gateway) -> None:
    async def update() -> dict[str, Any]:
        body: dict[str, Any] = (await gateway.preview("crm.update_customer", RENAME)).json()
        return body

    assert [(await update())["intent"]["status"] for _ in range(5)] == ["approved"] * 5
    sixth = await update()
    assert sixth["intent"]["decision"]["matched_rules"] == ["crm-update-burst-needs-human"]
    assert sixth["intent"]["decision"]["reasons"] == [
        "Изменения клиентов агентом без человека за час: "
        "уже 5, эта операция доведёт до 6 при лимите 5"
    ]


async def test_demo_reset_starts_the_count_again(gateway: Gateway) -> None:
    await allowed(gateway, 4)
    assert (await gateway.operator.post("/admin/reset")).status_code == 200
    gateway.clock.advance(1)

    await allowed(gateway, 4)
    assert await next_status(gateway) == "pending_approval"


async def test_window_slides_after_a_demo_reset(gateway: Gateway) -> None:
    assert (await gateway.operator.post("/admin/reset")).status_code == 200
    gateway.clock.advance(1)
    for body in await allowed(gateway, 4):
        assert (await execute(gateway, body)).status_code == 200
    gateway.clock.advance(24 * 3600)

    await allowed(gateway, 1)


async def test_reset_mark_means_nothing_outside_demo(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(demo_mode=False)
    await allowed(gateway, 4)
    refused = await gateway.operator.post("/admin/reset")
    assert refused.json()["error"]["code"] == "demo_mode_disabled"
    async with gateway.container.uow() as uow:
        assert await uow.kv.get("spending_reset:bank") is None
        await mark_spending_reset(uow, "bank", gateway.clock.now())
        await uow.commit()
    gateway.clock.advance(1)

    assert await next_status(gateway) == "pending_approval"


async def fill_and_withdraw(gateway: Gateway) -> None:
    for _ in range(20):
        body = await preview(gateway, LARGE)
        assert body["intent"]["status"] == "pending_approval"
        await gateway.client.post(f"/v1/intents/{body['intent']['id']}/cancel")


async def test_demo_reset_forgets_withdrawn_requests(gateway: Gateway) -> None:
    await fill_and_withdraw(gateway)
    gateway.clock.advance(1)
    assert (await gateway.preview("bank.transfer", LARGE)).status_code == 429

    assert (await gateway.operator.post("/admin/reset")).status_code == 200
    gateway.clock.advance(1)

    await fill_and_withdraw(gateway)
    assert (await gateway.preview("bank.transfer", LARGE)).status_code == 429


async def test_pending_reset_mark_means_nothing_outside_demo(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(demo_mode=False)
    await fill_and_withdraw(gateway)
    async with gateway.container.uow() as uow:
        await mark_pending_reset(uow, gateway.clock.now())
        await uow.commit()
    gateway.clock.advance(1)

    assert (await gateway.preview("bank.transfer", LARGE)).status_code == 429


async def test_uncountable_limit_keeps_the_active_policy(gateway: Gateway) -> None:
    raw = gateway.policies_path.read_text(encoding="utf-8")
    broken = raw.replace("field: amount, window: 24h", "field: amont, window: 24h")
    gateway.policies_path.write_text(broken, encoding="utf-8")

    refused = await gateway.operator.post("/admin/policies/reload")

    assert refused.status_code == 422
    assert "'amont' must be a required number" in refused.json()["error"]["details"]["error"]
    rules = (await gateway.operator.get("/admin/policies")).json()["rules"]
    (daily,) = [r for r in rules if r["id"] == DAILY]
    assert daily["limit"] == {
        "field": "amount",
        "window_seconds": 86400,
        "max": "4000",
        "per_agent": True,
        "group_by": [],
    }


@pytest.fixture(params=["sql", "memory"])
async def uow(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[UnitOfWorkFactory]:
    if request.param == "memory":
        yield InMemoryUnitOfWorkFactory()
        return
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db"
    upgrade(url)
    engine = create_engine(url)
    yield SqlUnitOfWorkFactory(engine, TEST_AUDIT_CHAIN)
    await engine.dispose()


NOW = DEFAULT_NOW + timedelta(hours=1)
LIVE = NOW + timedelta(seconds=1)
ALL = SpendingFilter(
    action=ActionName("bank", "transfer"),
    since=DEFAULT_NOW - timedelta(hours=1),
    now=NOW,
    amount_field="amount",
)
SPENT = {
    IntentStatus.EXECUTING,
    IntentStatus.EXECUTED,
    IntentStatus.UNKNOWN,
    IntentStatus.ROLLED_BACK,
    IntentStatus.APPROVED,
}


async def spent(uow: UnitOfWorkFactory, flt: SpendingFilter) -> Decimal:
    async with uow(read_only=True) as tx:
        return await tx.intents.spent(flt)


@pytest.mark.parametrize("status", list(IntentStatus))
async def test_which_statuses_are_spent(uow: UnitOfWorkFactory, status: IntentStatus) -> None:
    async with uow() as tx:
        await tx.intents.add(make_intent(status=status, expires_at=LIVE))
        await tx.commit()
    assert await spent(uow, ALL) == (Decimal(100) if status in SPENT else 0)


async def test_spent_filters(uow: UnitOfWorkFactory) -> None:
    params = {"from_account": "ACC-1", "to_account": "ACC-2", "amount": Decimal("0.1")}
    executed = IntentStatus.EXECUTED
    early = DEFAULT_NOW - timedelta(hours=2)
    intents = [
        make_intent("int_1", params=params, status=executed),
        make_intent("int_2", params={**params, "amount": Decimal("0.2")}, status=executed),
        make_intent("int_3", params={**params, "to_account": "ACC-3"}, status=executed),
        make_intent("int_4", params=params, status=executed, agent_id="other"),
        make_intent("int_5", params=params, status=executed, action=ActionName("bank", "refund")),
        make_intent("int_6", params=params, status=IntentStatus.APPROVED, expires_at=NOW),
        make_intent("int_7", params=params, status=executed, created_at=early),
        make_intent(
            "int_8",
            params={**params, "amount": Decimal(5)},
            status=executed,
            created_at=early,
            decided_at=DEFAULT_NOW,
            decided_by="web:admin",
        ),
    ]
    async with uow() as tx:
        for intent in intents:
            await tx.intents.add(intent)
        await tx.commit()

    assert await spent(uow, ALL) == Decimal("5.5")
    cases: list[tuple[SpendingFilter, str]] = [
        (replace(ALL, autonomous_only=True), "0.5"),
        (replace(ALL, autonomous_only=True, agent_id="demo-agent"), "0.4"),
        (replace(ALL, autonomous_only=True, group={"to_account": "ACC-3"}), "0.1"),
        (replace(ALL, autonomous_only=True, exclude="int_2"), "0.3"),
        (replace(ALL, amount_field=None), "5"),
        (replace(ALL, since=DEFAULT_NOW), "0"),
    ]
    for flt, expected in cases:
        assert await spent(uow, flt) == Decimal(expected), flt
