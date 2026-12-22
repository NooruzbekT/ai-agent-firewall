from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import replace

import pytest
from aiogram import Bot
from aiogram.methods import SendMessage

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.auth import RecordAuthFailure
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.security_events import RecentBypassAttempts
from aff.gateway.domain.connectors import SecurityEvent
from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.infrastructure.notifications.telegram.bot import TelegramDecisions
from aff.gateway.infrastructure.notifications.telegram.format import MAX_TEXT
from aff.gateway.infrastructure.notifications.telegram.notifier import TelegramNotifier
from aff.gateway.infrastructure.notifications.telegram.security import (
    SHOW_BYPASS,
    bypass_details,
    bypass_text,
)
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.telegram import BOT_TOKEN, FakeSession, MemoryStore
from tests.fakes.uow import InMemoryUnitOfWorkFactory
from tests.unit.application.test_security_events import Source, event, sync_for

ADMIN = 1001
STRANGER = 2002


def visible(text: str) -> str:
    """Telegram считает лимит по тексту после разбора разметки."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


async def synced(
    uow: InMemoryUnitOfWorkFactory, count: int, worst: SecurityEvent | None = None
) -> None:
    log = [replace(worst, id=str(n)) if worst else event(n) for n in range(1, count + 1)]
    await sync_for(uow, Source("bank", (), log=log))()


async def records(count: int, worst: SecurityEvent | None = None) -> Sequence[AuditRecord]:
    uow = InMemoryUnitOfWorkFactory()
    await synced(uow, count, worst)
    return await RecentBypassAttempts(uow)()


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def bot(session: FakeSession) -> Bot:
    return Bot(BOT_TOKEN, session=session)


class TestFormat:
    def test_summary_counts_every_connector(self) -> None:
        text = bypass_text({"bank": 3, "<b>crm": 2})
        assert "Новые попытки обхода шлюза: 5" in text
        assert "bank: 3" in text
        assert "&lt;b&gt;crm: 2" in text

    async def test_details_escape_and_fit_the_limit(self) -> None:
        noisy = replace(
            event(1),
            path="/<script>" + "a" * 5000,
            method="X" * 300,
            reason="r" * 300,
            client="<img>" * 100,
        )
        text = bypass_details(await records(10, noisy))
        assert "<script>" not in text
        assert "&lt;script&gt;" in text
        assert len(visible(text)) <= MAX_TEXT

    async def test_details_show_what_happened(self) -> None:
        text = bypass_details(await records(1))
        assert "missing_api_key" in text
        assert "GET <code>/accounts</code>" in text
        assert "2026-" in text
        assert " UTC <code>bank</code>" in text

    def test_no_attempts(self) -> None:
        assert bypass_details([]) == "Попыток обхода в журнале нет."


class TestNotifier:
    async def test_summary_is_silent_with_details_button(
        self, bot: Bot, session: FakeSession
    ) -> None:
        notifier = TelegramNotifier(bot, [ADMIN], MemoryStore())
        notifier.start()

        await notifier.notify_bypass({"bank": 2})
        await notifier.flush()

        (sent,) = session.of(SendMessage)
        assert sent.disable_notification is True
        assert sent.reply_markup.inline_keyboard[0][0].callback_data == SHOW_BYPASS
        await notifier.aclose()

    async def test_alerts_keep_their_sound(self, bot: Bot, session: FakeSession) -> None:
        notifier = TelegramNotifier(bot, [ADMIN], MemoryStore())
        notifier.start()

        await notifier.notify_alert("rollback failed", {"operation_id": "op_1"})
        await notifier.flush()

        (sent,) = session.of(SendMessage)
        assert sent.disable_notification is None
        await notifier.aclose()


class TestDetailsButton:
    @staticmethod
    def decisions(uow: InMemoryUnitOfWorkFactory) -> TelegramDecisions:
        async def unused(intent_id: str, *, by: str) -> IntentResult:
            raise AssertionError("no decision expected")

        return TelegramDecisions(
            approve=unused,
            reject=unused,
            record_auth_failure=RecordAuthFailure(uow, AuditWriter(FixedClock(), SeqIdGenerator())),
            recent_bypass=RecentBypassAttempts(uow),
            admin_ids=[ADMIN],
        )

    async def test_admin_sees_recent_attempts(self) -> None:
        uow = InMemoryUnitOfWorkFactory()
        await synced(uow, 2)

        text = await self.decisions(uow).bypass_details(ADMIN)

        assert text is not None
        assert "Последние попытки обхода (2)" in text

    async def test_stranger_is_refused_and_audited(self) -> None:
        uow = InMemoryUnitOfWorkFactory()

        assert await self.decisions(uow).bypass_details(STRANGER) is None
        assert uow.events() == ["auth_failed"]
        assert uow.store.audit[0].event.data["path"] == "callback:bypass"
