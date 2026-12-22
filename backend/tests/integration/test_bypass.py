from __future__ import annotations

from typing import Any

from aff.gateway.bootstrap.container import Container, Overrides
from aff.gateway.domain.entities.audit_event import AuditEventType
from tests.integration.conftest import Gateway, GatewayFactory
from tests.support.mocks import MockService, client_for

PATHS = {"bank": "/accounts", "crm": "/customers"}
ALERT_EVERY = 300  # BYPASS_ALERT_INTERVAL_SECONDS по умолчанию


async def bypass(
    service: MockService, key: str | None = None, params: dict[str, str] | None = None
) -> None:
    """Прямой запрос к системе мимо шлюза: без ключа или с подобранным."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with client_for(service, auth=False, headers=headers) as client:
        assert (await client.get(PATHS[service.name], params=params)).status_code == 401


async def blocked(gateway: Gateway) -> list[dict[str, Any]]:
    return [
        dict(r.event.data)
        for r in await gateway.audit()
        if r.event.event == AuditEventType.BYPASS_ATTEMPT_BLOCKED
    ]


async def sync(gateway: Gateway) -> None:
    await gateway.container.sync_security_events()


async def test_bypass_attempt_appears_in_audit(gateway: Gateway) -> None:
    await bypass(gateway.bank)
    await bypass(gateway.crm, key="guessed-key")

    await sync(gateway)

    events = await blocked(gateway)
    assert sorted((e["connector"], e["reason"], e["method"], e["path"]) for e in events) == [
        ("bank", "missing_api_key", "GET", "/accounts"),
        ("crm", "invalid_api_key", "GET", "/customers"),
    ]
    records = [
        r for r in await gateway.audit() if r.event.event == AuditEventType.BYPASS_ATTEMPT_BLOCKED
    ]
    assert {(r.event.actor, r.event.agent_id) for r in records} == {("gateway", None)}
    assert gateway.notifier.bypass == [{"bank": 1, "crm": 1}]

    await sync(gateway)
    assert len(await blocked(gateway)) == 2


async def test_dashboard_sees_attempts_and_chain_stays_valid(gateway: Gateway) -> None:
    await bypass(gateway.bank)
    await bypass(gateway.crm)
    await sync(gateway)

    page = await gateway.operator.get("/admin/audit", params={"event": "bypass_attempt_blocked"})
    items = page.json()["items"]
    assert {i["data"]["connector"] for i in items} == {"bank", "crm"}
    assert {"event_id", "client", "occurred_at"} <= set(items[0]["data"])
    verify = (await gateway.operator.get("/admin/audit/verify")).json()
    assert verify["valid"] is True
    summary = (await gateway.operator.get("/admin/summary")).json()
    assert summary["counters"]["bypass_attempts"] == 2


async def test_query_values_never_reach_the_audit(gateway: Gateway) -> None:
    await bypass(gateway.bank, params={"api_key": "stolen-secret", "page": "2"})

    await sync(gateway)

    (event,) = await blocked(gateway)
    assert event["path"] == "/accounts?api_key=***&page=***"
    assert "stolen-secret" not in str(await gateway.audit())


async def test_sync_is_scheduled(gateway: Gateway) -> None:
    """Контейнер без запуска: работающий планировщик сразу пошёл бы в моки."""
    settings = gateway.container.settings.model_copy(
        update={
            "background_jobs": True,
            "security_events_interval_seconds": 7,
            "reconcile_interval_seconds": 11,
        }
    )
    env = {
        "BANK_BASE_URL": gateway.bank.base_url,
        "BANK_API_KEY": gateway.bank.api_key,
        "CRM_BASE_URL": gateway.crm.base_url,
        "CRM_API_KEY": gateway.crm.api_key,
    }
    container = Container(settings, env, Overrides(notifier=gateway.notifier))
    try:
        jobs = {job.name: job for job in container.scheduler.jobs}
        assert jobs["sync_security_events"].interval_seconds == 7
        assert jobs["sync_security_events"].run is container.sync_security_events
        assert jobs["reconcile_operations"].interval_seconds == 11
        assert jobs["reconcile_operations"].run is container.reconcile_operations
    finally:
        await container.aclose()


async def test_unreachable_target_does_not_stop_the_others(gateway: Gateway) -> None:
    await bypass(gateway.bank)
    await bypass(gateway.crm)
    gateway.plugs["bank"].connected = False

    await sync(gateway)
    assert [e["connector"] for e in await blocked(gateway)] == ["crm"]

    gateway.plugs["bank"].connected = True
    await sync(gateway)
    assert [e["connector"] for e in await blocked(gateway)] == ["crm", "bank"]


async def test_mentions_are_batched(gateway: Gateway) -> None:
    await bypass(gateway.bank)
    await sync(gateway)
    assert gateway.notifier.bypass == [{"bank": 1}]

    await bypass(gateway.bank)
    await bypass(gateway.bank)
    await bypass(gateway.crm)
    await sync(gateway)
    assert gateway.notifier.bypass == [{"bank": 1}]
    assert len(await blocked(gateway)) == 4

    gateway.clock.advance(ALERT_EVERY)
    await sync(gateway)
    assert gateway.notifier.bypass == [{"bank": 1}, {"bank": 2, "crm": 1}]

    gateway.clock.advance(ALERT_EVERY)
    await sync(gateway)
    assert len(gateway.notifier.bypass) == 2


async def test_mentions_can_be_turned_off(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(bypass_alert_interval_seconds=0)
    await bypass(gateway.bank)

    await sync(gateway)

    assert len(await blocked(gateway)) == 1
    assert gateway.notifier.bypass == []
