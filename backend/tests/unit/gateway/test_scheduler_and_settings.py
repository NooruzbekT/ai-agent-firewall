from __future__ import annotations

import asyncio

import pytest
from pydantic import SecretStr, ValidationError

from aff.gateway.bootstrap.settings import GatewaySettings, parse_chat_ids
from aff.gateway.infrastructure.background.scheduler import PeriodicJob, Scheduler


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

    def test_interval_must_be_positive(self) -> None:
        async def job() -> None:
            return None

        with pytest.raises(ValueError, match="interval"):
            PeriodicJob("bad", 0, job)


def test_admin_key_must_differ_from_agent_keys() -> None:
    with pytest.raises(ValidationError, match="ADMIN_API_KEY must differ"):
        GatewaySettings(
            token_secret=SecretStr("t"),
            agent_api_keys=SecretStr("ops:shared,other"),
            admin_api_key=SecretStr("shared"),
        )


def test_stuck_threshold_must_outlive_longest_call_chain() -> None:
    def settings(stuck_after: float) -> GatewaySettings:
        return GatewaySettings(
            token_secret=SecretStr("t"),
            agent_api_keys=SecretStr("agent"),
            admin_api_key=SecretStr("admin"),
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
                token_secret=SecretStr("t"),
                agent_api_keys=SecretStr("k"),
                admin_api_key=SecretStr("a"),
                telegram_admin_chat_ids=raw,
            )
