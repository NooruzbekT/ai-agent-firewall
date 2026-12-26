from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import structlog
from pydantic import SecretStr, ValidationError

from aff.gateway.bootstrap.settings import (
    GatewaySettings,
    parse_chat_ids,
    parse_public_url,
    parse_utc_offset,
)
from aff.gateway.infrastructure.background.scheduler import PeriodicJob, Scheduler

AUDIT = "a" * 32


class TestScheduler:
    async def test_failing_run_does_not_stop_the_job(self) -> None:
        runs = 0
        done = asyncio.Event()

        async def job() -> None:
            nonlocal runs
            runs += 1
            if runs >= 3:
                done.set()
            raise RuntimeError("transient")

        scheduler = Scheduler([PeriodicJob("flaky", 0.001, job)])
        scheduler.start()
        await asyncio.wait_for(done.wait(), 2)
        await scheduler.aclose()
        stopped_at = runs
        await asyncio.sleep(0.01)
        assert runs == stopped_at >= 3

    async def test_second_start_does_not_duplicate_jobs(self) -> None:
        ran = asyncio.Event()
        runs = 0

        async def job() -> None:
            nonlocal runs
            runs += 1
            ran.set()

        scheduler = Scheduler([PeriodicJob("once", 60, job)])
        scheduler.start()
        scheduler.start()
        await asyncio.wait_for(ran.wait(), 2)
        await asyncio.sleep(0.01)
        await scheduler.aclose()
        assert runs == 1

    async def test_every_run_has_its_own_log_context(self) -> None:
        seen: list[dict[str, object]] = []
        done = asyncio.Event()

        async def job() -> None:
            seen.append(structlog.contextvars.get_contextvars())
            if len(seen) == 2:
                done.set()

        scheduler = Scheduler([PeriodicJob("sweep", 0.001, job)])
        scheduler.start()
        await asyncio.wait_for(done.wait(), 2)
        await scheduler.aclose()

        assert [c["job"] for c in seen[:2]] == ["sweep", "sweep"]
        assert len({c["request_id"] for c in seen[:2]}) == 2
        assert structlog.contextvars.get_contextvars() == {}

    def test_interval_must_be_positive(self) -> None:
        async def job() -> None:
            return None

        with pytest.raises(ValueError, match="interval"):
            PeriodicJob("bad", 0, job)


def test_admin_key_must_differ_from_agent_keys() -> None:
    with pytest.raises(ValidationError, match="ADMIN_API_KEY must differ"):
        GatewaySettings(
            demo_mode=True,
            token_secret=SecretStr("t"),
            audit_secret=SecretStr(AUDIT),
            agent_api_keys=SecretStr("ops:shared,other"),
            admin_api_key=SecretStr("shared"),
        )


def test_stuck_threshold_must_outlive_longest_call_chain() -> None:
    def settings(stuck_after: float) -> GatewaySettings:
        return GatewaySettings(
            demo_mode=True,
            token_secret=SecretStr("t"),
            agent_api_keys=SecretStr("agent"),
            admin_api_key=SecretStr("admin"),
            audit_secret=SecretStr(AUDIT),
            connector_timeout_seconds=5.0,
            reconcile_stuck_after_seconds=stuck_after,
        )

    with pytest.raises(ValidationError, match=r"RECONCILE_STUCK_AFTER_SECONDS must exceed 29\.2"):
        settings(29.2)
    assert settings(29.3).reconcile_stuck_after_seconds == 29.3


class TestTelegramSettings:
    def test_parse_chat_ids(self) -> None:
        assert parse_chat_ids(" 123, 456 ,,123 ") == frozenset({123, 456})
        assert parse_chat_ids("") == frozenset()

    @pytest.mark.parametrize(("raw", "match"), [("12a", "not a number"), ("-100123", "group")])
    def test_rejected(self, raw: str, match: str) -> None:
        with pytest.raises(ValueError, match=match):
            parse_chat_ids(raw)
        with pytest.raises(ValidationError):
            GatewaySettings(
                demo_mode=True,
                token_secret=SecretStr("t"),
                audit_secret=SecretStr(AUDIT),
                agent_api_keys=SecretStr("k"),
                admin_api_key=SecretStr("a"),
                telegram_admin_chat_ids=raw,
            )

    @pytest.mark.parametrize(
        ("raw", "hours"), [("+06:00", 6), ("-03:30", -3.5), (" +00:00 ", 0), ("", None)]
    )
    def test_utc_offset(self, raw: str, hours: float | None) -> None:
        zone = parse_utc_offset(raw)
        assert (zone and zone.utcoffset(None)) == (
            None if hours is None else timedelta(hours=hours)
        )

    @pytest.mark.parametrize("raw", ["6", "+6:00", "+06:75", "+15:00", "Asia/Bishkek"])
    def test_bad_utc_offset(self, raw: str) -> None:
        with pytest.raises(ValueError, match=r"\+06:00"):
            parse_utc_offset(raw)

    def test_dashboard_url(self) -> None:
        assert parse_public_url(" https://fw.example.com/ ") == "https://fw.example.com"
        assert parse_public_url("") is None

    @pytest.mark.parametrize(
        "raw", ["http://localhost:8080", "http://127.0.0.1:8080", "ftp://fw.example.com", "fw"]
    )
    def test_dashboard_url_the_phone_cannot_open(self, raw: str) -> None:
        with pytest.raises(ValueError, match="localhost"):
            parse_public_url(raw)

    @pytest.mark.parametrize(
        "bad", [{"telegram_utc_offset": "6"}, {"dashboard_public_url": "http://localhost:8080"}]
    )
    def test_bad_values_stop_the_start(self, bad: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            GatewaySettings(
                demo_mode=True,
                token_secret=SecretStr("t"),
                audit_secret=SecretStr(AUDIT),
                agent_api_keys=SecretStr("k"),
                admin_api_key=SecretStr("a"),
                **bad,  # type: ignore[arg-type]
            )


def test_settings_errors_do_not_echo_secrets() -> None:
    with pytest.raises(ValidationError) as exc:
        GatewaySettings(
            demo_mode=True,
            token_secret=SecretStr("t"),
            audit_secret=SecretStr(AUDIT),
            agent_api_keys=SecretStr("a:k1,:LEAKED-AGENT-KEY"),
            admin_api_key=SecretStr("adm"),
        )
    assert "LEAKED-AGENT-KEY" not in str(exc.value)


@pytest.mark.parametrize(
    "other",
    ["token_secret", "admin_api_key", "gateway_signing_secret", "agent_api_keys"],
)
def test_audit_secret_must_differ_from_every_other_secret(other: str) -> None:
    secret = "s" * 40
    values = {
        "token_secret": "t",
        "agent_api_keys": "k",
        "admin_api_key": "a",
        "gateway_signing_secret": "g",
        other: secret,
    }
    with pytest.raises(ValidationError, match="AUDIT_SECRET must differ") as exc:
        GatewaySettings.model_validate(
            {"audit_secret": SecretStr(secret), "demo_mode": True}
            | {k: SecretStr(v) for k, v in values.items()}
        )
    assert secret not in str(exc.value)


@pytest.mark.parametrize("weak", ["", "change-me-three", "x" * 31])
def test_weak_audit_secret_is_rejected(weak: str) -> None:
    with pytest.raises(ValidationError, match="audit_secret") as exc:
        GatewaySettings(
            demo_mode=True,
            token_secret=SecretStr("t"),
            audit_secret=SecretStr(weak),
            agent_api_keys=SecretStr("k"),
            admin_api_key=SecretStr("a"),
        )
    assert weak not in str(exc.value) or not weak


def test_anchor_interval_must_be_positive() -> None:
    with pytest.raises(ValidationError, match="audit_anchor_interval_seconds"):
        GatewaySettings(
            demo_mode=True,
            token_secret=SecretStr("t"),
            audit_secret=SecretStr(AUDIT),
            agent_api_keys=SecretStr("k"),
            admin_api_key=SecretStr("a"),
            audit_anchor_interval_seconds=0,
        )


STRONG = {
    "token_secret": "t" * 32,
    "admin_api_key": "m" * 32,
    "agent_api_keys": "demo-agent:" + "k" * 32,
    "gateway_signing_secret": "g" * 32,
}


@pytest.mark.parametrize(
    ("field", "name"),
    [
        ("token_secret", "TOKEN_SECRET"),
        ("admin_api_key", "ADMIN_API_KEY"),
        ("agent_api_keys", "AGENT_API_KEYS"),
        ("gateway_signing_secret", "GATEWAY_SIGNING_SECRET"),
    ],
)
def test_example_secrets_are_rejected_outside_demo(field: str, name: str) -> None:
    weak = "x" * 31
    values = STRONG | {field: weak}
    with pytest.raises(ValidationError, match=f"DEMO_MODE=false needs .*{name}") as exc:
        GatewaySettings.model_validate(
            {"audit_secret": SecretStr(AUDIT)} | {k: SecretStr(v) for k, v in values.items()}
        )
    assert weak not in str(exc.value)


def test_strong_secrets_pass_outside_demo_and_signing_is_optional() -> None:
    values = STRONG | {"gateway_signing_secret": ""}
    settings = GatewaySettings.model_validate(
        {"audit_secret": SecretStr(AUDIT)} | {k: SecretStr(v) for k, v in values.items()}
    )
    assert settings.demo_mode is False


def test_one_weak_agent_key_among_strong_is_rejected() -> None:
    values = STRONG | {"agent_api_keys": f"strong:{'k' * 32},weak:short"}
    with pytest.raises(ValidationError, match=r"DEMO_MODE=false needs .*AGENT_API_KEYS"):
        GatewaySettings.model_validate(
            {"audit_secret": SecretStr(AUDIT)} | {k: SecretStr(v) for k, v in values.items()}
        )
