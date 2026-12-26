from __future__ import annotations

import json
import logging

import httpx2
import pytest
import structlog
from pydantic import SecretStr

from aff.shared.logging import configure_logging
from tests.fakes.telegram import BOT_TOKEN, FakeSession
from tests.integration.conftest import TRANSFER, Gateway, GatewayFactory
from tests.integration.test_permissions import error_code
from tests.integration.test_rollback import executed_transfer


def series(text: str) -> dict[str, float]:
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}


async def test_metrics_need_the_admin_key(gateway: Gateway) -> None:
    assert (await gateway.client.get("/metrics")).status_code == 401
    assert (await gateway.operator.get("/metrics")).status_code == 200


async def test_metrics_follow_decisions_and_outcomes(gateway: Gateway) -> None:
    await executed_transfer(gateway)
    await gateway.preview("bank.transfer", {**TRANSFER, "amount": "4500.00"})
    await gateway.preview("bank.transfer", {**TRANSFER, "to_account": "EXT-1"})
    await gateway.client.get("/no-such-page")

    response = await gateway.operator.get("/metrics")

    assert response.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    values = series(response.text)
    assert values['aff_decisions_total{effect="allow"}'] == 1
    assert values['aff_decisions_total{effect="require_approval"}'] == 1
    assert values['aff_decisions_total{effect="deny"}'] == 1
    assert values['aff_intents{status="pending_approval"}'] == 1
    assert values['aff_operations{status="executed"}'] == 1
    assert values["aff_audit_valid"] == 1
    name = "aff_http_request_duration_seconds"
    preview = 'method="POST",route="/v1/intents/preview",status="200"'
    assert values[f"{name}_count{{{preview}}}"] == 3
    assert values[f'{name}_bucket{{{preview},le="+Inf"}}'] == 3
    assert values[f"{name}_sum{{{preview}}}"] > 0
    assert values[f'{name}_count{{method="unmatched",route="unmatched",status="404"}}'] == 1


async def test_decisions_do_not_count_approved_tokens_as_allowed(gateway: Gateway) -> None:
    pending = await gateway.preview("bank.transfer", {**TRANSFER, "amount": "4500.00"})
    intent_id = pending.json()["intent"]["id"]
    assert (await gateway.operator.post(f"/admin/intents/{intent_id}/approve")).is_success

    values = series((await gateway.operator.get("/metrics")).text)

    assert values['aff_decisions_total{effect="allow"}'] == 0
    assert values['aff_decisions_total{effect="require_approval"}'] == 1


async def test_metrics_show_notifications_when_the_bot_is_configured(
    make_gateway: GatewayFactory,
) -> None:
    gateway = await make_gateway(
        telegram_session=FakeSession(),
        telegram_bot_token=SecretStr(BOT_TOKEN),
        telegram_admin_chat_ids="1001",
    )
    values = series((await gateway.operator.get("/metrics")).text)
    assert values['aff_notifications{state="failed"}'] == 0


async def test_ready_ignores_targets_but_not_the_database(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    anonymous = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=gateway.app), base_url="http://gateway"
    )
    for plug in gateway.plugs.values():
        plug.connected = False
    async with anonymous:
        ready = await anonymous.get("/ready")
        assert (ready.status_code, ready.json()) == (200, {"status": "ready"})

        def broken(**_: object) -> None:
            raise RuntimeError("disk I/O error")

        monkeypatch.setattr(gateway.container.check_readiness, "_uow", broken)
        not_ready = await anonymous.get("/ready")
        assert (not_ready.status_code, not_ready.json()) == (503, {"status": "not_ready"})
        assert (await anonymous.get("/health")).status_code == 200


async def test_agent_over_the_rate_gets_429(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(agent_rate_per_second=0.01, agent_rate_burst=2)
    for _ in range(2):
        assert (await gateway.client.get("/v1/actions")).status_code == 200

    refused = [await gateway.client.get("/v1/actions") for _ in range(3)]

    assert {(r.status_code, error_code(r)) for r in refused} == {(429, "rate_limited")}
    details = refused[0].json()["error"]["details"]
    assert refused[0].headers["Retry-After"] == str(details["retry_after_seconds"])
    assert int(refused[0].headers["Retry-After"]) > 90
    async with gateway.other_agent() as other:
        assert (await other.get("/v1/actions")).status_code == 200
    assert (await gateway.operator.get("/admin/summary")).status_code == 200
    digests = [r for r in await gateway.audit() if r.event.data.get("outcome") == "rate_limited"]
    assert [r.event.data["refused"] for r in digests] == [1]


async def test_call_with_an_invalid_body_takes_one_slot(make_gateway: GatewayFactory) -> None:
    gateway = await make_gateway(agent_rate_per_second=0.01, agent_rate_burst=2)
    assert (await gateway.client.post("/v1/intents/preview", json={})).status_code == 422

    statuses = [(await gateway.client.get("/v1/actions")).status_code for _ in range(2)]

    assert statuses == [200, 429]
    assert (await gateway.audit())[0].event.data["outcome"] == "validation_error"


async def test_wrong_keys_do_not_flood_the_journal(gateway: Gateway) -> None:
    headers = {"X-Agent-Key": "wrong", "X-Admin-Key": "wrong"}
    paths = ["/v1/actions", "/v1/no-such-page", "/admin/summary", "/metrics"] * 20
    statuses = [(await gateway.client.get(path, headers=headers)).status_code for path in paths]

    assert 429 in statuses
    assert (await gateway.events()).count("auth_failed") < 40
    assert (await gateway.client.get("/v1/actions")).status_code == 200
    assert (await gateway.operator.get("/admin/summary")).status_code == 200


async def test_every_log_line_of_a_request_has_its_id(
    gateway: Gateway, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    access = logging.getLogger("uvicorn.access")
    monkeypatch.setattr(access, "handlers", [logging.StreamHandler()])
    monkeypatch.setattr(access, "propagate", False)
    access.setLevel(logging.INFO)
    log = structlog.get_logger("test")

    async def chatty() -> bool:
        log.info("inside")
        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1", "GET", "/ready", "1.1", 200)
        return True

    monkeypatch.setattr(gateway.container, "check_readiness", chatty)
    configure_logging("INFO")
    try:
        await gateway.client.get("/ready", headers={"X-Request-Id": "req-42"})
        log.info("outside")
    finally:
        structlog.reset_defaults()

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(line["event"], line.get("request_id")) for line in lines] == [
        ("inside", "req-42"),
        ('127.0.0.1 - "GET /ready HTTP/1.1" 200', "req-42"),
        ("outside", None),
    ]
