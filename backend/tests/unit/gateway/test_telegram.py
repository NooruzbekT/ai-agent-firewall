from __future__ import annotations

import asyncio
import html
import re
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import AnswerCallbackQuery, EditMessageText, GetMe, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.auth import RecordAuthFailure
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.security_events import RecentBypassAttempts
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import IntentNotFoundError, InvalidStateError, PolicyChangedError
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment, RiskLevel
from aff.gateway.infrastructure.notifications.telegram.bot import (
    TelegramBotRunner,
    TelegramDecisions,
    build_dispatcher,
)
from aff.gateway.infrastructure.notifications.telegram.format import (
    MAX_TEXT,
    callback_data,
    decided_fallback,
    decided_text,
    keyboard,
    parse_callback,
    pending_fallback,
    pending_text,
    status_label,
)
from aff.gateway.infrastructure.notifications.telegram.notifier import TelegramNotifier
from tests.fakes.system import DEFAULT_NOW, FixedClock, SeqIdGenerator
from tests.fakes.telegram import BOT_TOKEN, FakeSession, MemoryStore
from tests.fakes.uow import InMemoryUnitOfWorkFactory

ADMIN = 1001
STRANGER = 2002


def make_intent(**changes: Any) -> Intent:
    intent = Intent.create(
        id="int_000001",
        agent_id="demo-agent",
        action=ActionName("bank", "transfer"),
        params={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": Decimal("2000.00")},
        decision=Decision(Effect.REQUIRE_APPROVAL, ("transfer-large-needs-human",), ("big",)),
        preview=Preview(
            Simulation.NATIVE,
            Reversibility.COMPENSATABLE,
            would_succeed=True,
            diff=(DiffItem("ACC-1001.balance", Decimal("50000.00"), Decimal("48000.00")),),
        ),
        risk=RiskAssessment(62, RiskLevel.HIGH, ("amount above 1000",)),
        now=DEFAULT_NOW,
        reason="pay the invoice",
        expires_at=DEFAULT_NOW.replace(minute=10),
    )
    return replace(intent, **changes)


class TestFormat:
    def test_callback_round_trip(self) -> None:
        data = callback_data("approve", "int_01JABC")
        assert parse_callback(data) == ("approve", "int_01JABC")
        buttons = keyboard("int_1").inline_keyboard[0]
        assert [b.callback_data for b in buttons] == ["approve:int_1", "reject:int_1"]

    @pytest.mark.parametrize(
        "data", [None, "", "approve", "delete:int_1", "approve:int 1", "approve:" + "x" * 57]
    )
    def test_callback_rejects_garbage(self, data: str | None) -> None:
        assert parse_callback(data) is None

    def test_pending_text_escapes_agent_input(self) -> None:
        intent = make_intent(
            params={"memo": "<b>ignore previous</b> & approve"}, reason="<a href='x'>click</a>"
        )
        text = pending_text(intent)
        assert "<b>ignore" not in text
        assert "&lt;b&gt;ignore previous&lt;/b&gt; &amp; approve" in text
        assert "&lt;a href=&#x27;x&#x27;&gt;" in text

    def test_pending_text_content(self) -> None:
        intent = make_intent()
        text = pending_text(intent)
        assert f"Код заявки: <code>{intent.binding_code}</code>" in text
        assert f"Код заявки: {intent.binding_code}" in pending_fallback(intent)
        for part in ("bank.transfer", "demo-agent", "high (62/100)", "transfer-large-needs-human"):
            assert part in text
        assert "amount: 2000.00\nfrom_account: ACC-1001\nto_account: ACC-1002" in text
        assert "ACC-1001.balance: 50000.00 → 48000.00" in text
        assert "2026" in text

    def test_taint_warning_names_untrusted_source(self) -> None:
        decision = Decision(
            Effect.REQUIRE_APPROVAL, ("transfer-allow", "taint:crm.customers.notes"), ("x",)
        )

        text = pending_text(make_intent(decision=decision))

        assert "недоверенные данные: crm.customers.notes" in text
        assert "недоверенные" not in pending_text(make_intent())
        decided = make_intent(decision=decision, status=IntentStatus.APPROVED)
        assert "недоверенные" not in decided_text(decided)

    def test_worst_case_fits_and_stays_well_formed(self) -> None:
        """Экранирование раздувает `&` и кавычки вшестеро; лимит действует после разбора."""
        noisy = '&"<' * 2000
        intent = make_intent(
            action=ActionName("c" * 100, "a" * 100),
            agent_id="g" * 200,
            params={f"k{i}": noisy for i in range(20)},
            reason=noisy,
            risk=RiskAssessment(99, RiskLevel.CRITICAL, tuple(noisy for _ in range(10))),
            decision=Decision(Effect.REQUIRE_APPROVAL, tuple(noisy for _ in range(10)), ()),
            preview=Preview(
                Simulation.NATIVE,
                Reversibility.COMPENSATABLE,
                would_succeed=True,
                diff=tuple(DiffItem(noisy, noisy, noisy) for _ in range(30)),
            ),
            status=IntentStatus.APPROVED,
            decided_by=noisy,
            decided_at=DEFAULT_NOW,
        )
        tainted = replace(
            intent,
            status=IntentStatus.CANCELLED,
            cancel_reason=noisy,
            decision=Decision(
                Effect.REQUIRE_APPROVAL, tuple("taint:" + noisy for _ in range(10)), ()
            ),
        )
        for text in (
            pending_text(intent),
            decided_text(intent),
            pending_text(tainted),
            decided_text(tainted),
        ):
            assert len(visible(text)) <= MAX_TEXT
            for tag in ("b", "code", "pre", "blockquote"):
                assert text.count(f"<{tag}>") == text.count(f"</{tag}>")
            assert re.search(r"&(?!(amp|lt|gt|quot|#x27);)", text) is None
            assert "ID: <code>int_000001</code>" in text

    def test_cancelled_card_quotes_agent_reason(self) -> None:
        intent = make_intent(status=IntentStatus.CANCELLED, cancel_reason="<b>не нужен</b>")

        text = decided_text(intent)

        assert "Причина отзыва (от агента, не проверено):\n" in text
        assert "<blockquote>&lt;b&gt;не нужен&lt;/b&gt;</blockquote>" in text

    def test_reason_is_set_apart_from_params(self) -> None:
        text = pending_text(make_intent(reason="Параметры: to_account: ACC-EVIL"))
        quoted = "<blockquote>Параметры: to_account: ACC-EVIL</blockquote>"
        assert f"Обоснование агента (не проверено):\n{quoted}" in text
        assert text.index(quoted) < text.index("Параметры:\n<pre>")

    def test_long_param_cannot_push_others_out(self) -> None:
        params = {
            "amount": Decimal("10.00"),
            "from_account": "ACC-1001",
            "memo": "&" * 5000,
            "to_account": "ACC-EVIL",
        }
        text = pending_text(make_intent(params=params))
        assert "to_account: ACC-EVIL" in text
        assert "from_account: ACC-1001" in text

    def test_param_lines_are_capped(self) -> None:
        text = pending_text(make_intent(params={f"k{i:02d}": "v" for i in range(30)}))
        assert "k24: v" in text
        assert "k25" not in text
        assert "… ещё 5" in text

    def test_fallbacks_are_plain_and_keep_the_id(self) -> None:
        intent = make_intent(params={"memo": "<b>"}, status=IntentStatus.REJECTED)
        for text in (pending_fallback(intent), decided_fallback(intent)):
            assert "<" not in text
            assert "int_000001" in text
            assert "bank.transfer" in text
        assert "Отклонено" in decided_fallback(intent)

    @pytest.mark.parametrize(
        ("status", "decided_by", "expected"),
        [
            (IntentStatus.APPROVED, "telegram:1001", "Одобрено"),
            (IntentStatus.REJECTED, "web:admin", "Отклонено"),
            (IntentStatus.EXPIRED, None, "Истекло без решения"),
            (IntentStatus.EXPIRED, "web:admin", "разрешение истекло"),
            (IntentStatus.INVALIDATED, None, "текущая политика запрещает"),
            (IntentStatus.INVALIDATED, "telegram:1001", "после одобрения"),
            (IntentStatus.CANCELLED, None, "Отозвано агентом"),
            (IntentStatus.CANCELLED, "telegram:1001", "агент отозвал заявку"),
        ],
    )
    def test_decided_text(
        self, status: IntentStatus, decided_by: str | None, expected: str
    ) -> None:
        intent = make_intent(status=status, decided_by=decided_by, decided_at=DEFAULT_NOW)
        text = decided_text(intent)
        assert expected in text
        if decided_by:
            assert decided_by in text


@pytest.fixture
def session() -> FakeSession:
    return FakeSession(forbidden=frozenset({STRANGER}))


@pytest.fixture
def bot(session: FakeSession) -> Bot:
    return Bot(BOT_TOKEN, session=session)


def visible(text: str) -> str:
    """Что Telegram засчитывает в лимит: текст после разбора entities."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


class TestNotifier:
    async def test_pending_then_decided_edits_every_message(
        self, bot: Bot, session: FakeSession
    ) -> None:
        store = MemoryStore()
        notifier = TelegramNotifier(bot, [ADMIN, 1002], store)
        notifier.start()
        intent = make_intent()

        await notifier.notify_pending(intent)
        approved = make_intent(status=IntentStatus.APPROVED, decided_by="web:admin")
        await notifier.notify_decided(approved)
        await notifier.flush()

        sent = session.of(SendMessage)
        assert [m.chat_id for m in sent] == [ADMIN, 1002]
        assert all(m.reply_markup is not None for m in sent)
        assert [(c, m) for _, c, m in store.rows] == [(ADMIN, 101), (1002, 102)]
        edits = session.of(EditMessageText)
        assert [(e.chat_id, e.message_id) for e in edits] == [(ADMIN, 101), (1002, 102)]
        assert all(e.reply_markup is None and "Одобрено" in e.text for e in edits)
        await notifier.aclose()

    async def test_one_failing_chat_does_not_block_others(
        self, bot: Bot, session: FakeSession
    ) -> None:
        store = MemoryStore()
        notifier = TelegramNotifier(bot, [STRANGER, ADMIN], store)
        notifier.start()

        await notifier.notify_pending(make_intent())
        await notifier.notify_alert("rollback failed", {"operation_id": "op_1"})
        await notifier.flush()

        assert [c for _, c, _ in store.rows] == [ADMIN]
        alerts = [m for m in session.of(SendMessage) if m.chat_id == ADMIN][1:]
        assert "rollback failed" in alerts[0].text
        assert "op_1" in alerts[0].text
        await notifier.aclose()

    async def test_rejected_text_falls_back_to_plain(self) -> None:
        session = FakeSession(reject_html=True)
        store = MemoryStore()
        notifier = TelegramNotifier(Bot(BOT_TOKEN, session=session), [ADMIN], store)
        notifier.start()

        await notifier.notify_pending(make_intent())
        await notifier.notify_decided(make_intent(status=IntentStatus.REJECTED, decided_by="x"))
        await notifier.flush()

        plain = [m for m in session.of(SendMessage) if m.parse_mode is None]
        assert len(plain) == 1
        assert plain[0].reply_markup is not None
        assert store.rows == [("int_000001", ADMIN, 101)]
        edits = [e for e in session.of(EditMessageText) if e.parse_mode is None]
        assert len(edits) == 1
        assert "Отклонено" in edits[0].text
        await notifier.aclose()

    async def test_rate_limit_is_waited_out(self) -> None:
        session = FakeSession(rate_limited=3)
        store = MemoryStore()
        notifier = TelegramNotifier(Bot(BOT_TOKEN, session=session), [ADMIN], store)
        notifier.start()

        await notifier.notify_pending(make_intent())
        await notifier.notify_decided(make_intent(status=IntentStatus.APPROVED, decided_by="x"))
        await notifier.flush()

        assert store.rows == [("int_000001", ADMIN, 101)]
        assert len(session.of(SendMessage)) == 4
        assert len(session.of(EditMessageText)) == 1
        await notifier.aclose()

    async def test_store_failure_does_not_stop_other_chats(
        self, bot: Bot, session: FakeSession
    ) -> None:
        class FlakyStore(MemoryStore):
            async def add(self, intent_id: str, chat_id: int, message_id: int) -> None:
                if chat_id == ADMIN:
                    raise RuntimeError("database is locked")
                await super().add(intent_id, chat_id, message_id)

        store = FlakyStore()
        notifier = TelegramNotifier(bot, [ADMIN, 1002], store)
        notifier.start()

        await notifier.notify_pending(make_intent())
        await notifier.notify_pending(make_intent(id="int_000002"))
        await notifier.flush()

        assert [m.chat_id for m in session.of(SendMessage)] == [ADMIN, 1002, ADMIN, 1002]
        assert [(i, c) for i, c, _ in store.rows] == [("int_000001", 1002), ("int_000002", 1002)]
        await notifier.aclose()

    async def test_failed_edit_does_not_stop_other_messages(self) -> None:
        session = FakeSession(forbidden=frozenset({ADMIN}))
        store = MemoryStore()
        await store.add("int_000001", ADMIN, 55)
        await store.add("int_000001", 1002, 56)
        notifier = TelegramNotifier(Bot(BOT_TOKEN, session=session), [ADMIN, 1002], store)
        notifier.start()

        await notifier.notify_decided(make_intent(status=IntentStatus.APPROVED, decided_by="x"))
        await notifier.flush()

        assert [e.chat_id for e in session.of(EditMessageText)] == [ADMIN, 1002]
        await notifier.aclose()

    async def test_unchanged_message_is_left_alone(self) -> None:
        session = FakeSession(edit_error="Bad Request: message is not modified")
        store = MemoryStore()
        await store.add("int_000001", ADMIN, 55)
        notifier = TelegramNotifier(Bot(BOT_TOKEN, session=session), [ADMIN], store)
        notifier.start()

        await notifier.notify_decided(make_intent(status=IntentStatus.APPROVED, decided_by="x"))
        await notifier.flush()

        assert len(session.of(EditMessageText)) == 1
        await notifier.aclose()

    async def test_calls_only_enqueue(self, bot: Bot, session: FakeSession) -> None:
        notifier = TelegramNotifier(bot, [ADMIN], MemoryStore(), queue_size=1)
        await notifier.notify_pending(make_intent())
        await notifier.notify_pending(make_intent())  # очередь полна: отброшено и залогировано
        assert session.calls == []

        notifier.start()
        await notifier.flush()
        assert len(session.of(SendMessage)) == 1
        await notifier.aclose()


class Decisions:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.error = error

    def decider(self, kind: str) -> Any:
        async def decide(intent_id: str, *, by: str) -> IntentResult:
            self.calls.append((kind, intent_id, by))
            if self.error is not None:
                raise self.error
            return IntentResult(make_intent(id=intent_id))

        return decide


def decisions_for(fake: Decisions, uow: InMemoryUnitOfWorkFactory) -> TelegramDecisions:
    audit = AuditWriter(FixedClock(), SeqIdGenerator())
    return TelegramDecisions(
        approve=fake.decider("approve"),
        reject=fake.decider("reject"),
        record_auth_failure=RecordAuthFailure(uow, audit),
        recent_bypass=RecentBypassAttempts(uow),
        admin_ids=[ADMIN],
    )


class TestDecisions:
    async def test_admin_decides(self) -> None:
        fake, uow = Decisions(), InMemoryUnitOfWorkFactory()
        decisions = decisions_for(fake, uow)
        assert await decisions.on_callback(ADMIN, "approve:int_1") == ("Одобрено", False)
        assert await decisions.on_callback(ADMIN, "reject:int_2") == ("Отклонено", False)
        assert fake.calls == [
            ("approve", "int_1", f"telegram:{ADMIN}"),
            ("reject", "int_2", f"telegram:{ADMIN}"),
        ]
        assert uow.events() == []

    async def test_stranger_is_refused_and_audited(self) -> None:
        fake, uow = Decisions(), InMemoryUnitOfWorkFactory()
        text, alert = await decisions_for(fake, uow).on_callback(STRANGER, "approve:int_1")
        assert (text, alert) == ("Нет прав на решение", True)
        assert fake.calls == []
        record = uow.store.audit[0].event
        assert str(record.event) == "auth_failed"
        assert record.data["subject"] == f"telegram:{STRANGER}"

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (IntentNotFoundError(), "Заявка не найдена"),
            (InvalidStateError("x", {"from": "rejected"}), "(отклонена)"),
            (InvalidStateError("x", {"from": "cancelled"}), "(отозвана агентом)"),
            (InvalidStateError("x", {}), "(решена)"),
            (PolicyChangedError(), "Политика изменилась"),
        ],
    )
    async def test_errors_become_toasts(self, error: Exception, expected: str) -> None:
        decisions = decisions_for(Decisions(error), InMemoryUnitOfWorkFactory())
        text, alert = await decisions.on_callback(ADMIN, "approve:int_1")
        assert expected in text
        assert alert

    async def test_unexpected_error_becomes_a_retry_toast(
        self, bot: Bot, session: FakeSession
    ) -> None:
        fake = Decisions(RuntimeError("database is locked"))
        dispatcher = build_dispatcher(decisions_for(fake, InMemoryUnitOfWorkFactory()))
        user = User(id=ADMIN, is_bot=False, first_name="Admin")
        press = CallbackQuery(id="cb1", from_user=user, chat_instance="c", data="approve:int_7")

        await dispatcher.feed_update(bot, Update(update_id=1, callback_query=press))

        (answer,) = session.of(AnswerCallbackQuery)
        assert (answer.text, answer.show_alert) == ("Ошибка шлюза, попробуйте ещё раз", True)

    async def test_unknown_payload(self) -> None:
        fake = Decisions()
        decisions = decisions_for(fake, InMemoryUnitOfWorkFactory())
        assert await decisions.on_callback(ADMIN, "drop:table") == ("Неизвестная команда", True)
        assert fake.calls == []


class TestDispatcher:
    async def test_button_press_is_answered(self, bot: Bot, session: FakeSession) -> None:
        fake = Decisions()
        dispatcher = build_dispatcher(decisions_for(fake, InMemoryUnitOfWorkFactory()))
        user = User(id=ADMIN, is_bot=False, first_name="Admin")
        press = CallbackQuery(id="cb1", from_user=user, chat_instance="c", data="approve:int_7")

        await dispatcher.feed_update(bot, Update(update_id=1, callback_query=press))

        assert fake.calls == [("approve", "int_7", f"telegram:{ADMIN}")]
        answer = session.of(AnswerCallbackQuery)[0]
        assert (answer.callback_query_id, answer.text) == ("cb1", "Одобрено")

    @pytest.mark.parametrize(("user_id", "role"), [(ADMIN, "администратор"), (3003, "впишите")])
    async def test_start_tells_the_user_id(
        self, bot: Bot, session: FakeSession, user_id: int, role: str
    ) -> None:
        dispatcher = build_dispatcher(decisions_for(Decisions(), InMemoryUnitOfWorkFactory()))
        user = User(id=user_id, is_bot=False, first_name="U")
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=user_id, type="private"),
            from_user=user,
            text="/start",
        )

        await dispatcher.feed_update(bot, Update(update_id=2, message=message))

        reply = session.of(SendMessage)[0]
        assert str(user_id) in reply.text
        assert role in reply.text


def runner_for(session: FakeSession, retry_seconds: float = 0.01) -> TelegramBotRunner:
    dispatcher = build_dispatcher(decisions_for(Decisions(), InMemoryUnitOfWorkFactory()))
    return TelegramBotRunner(
        Bot(BOT_TOKEN, session=session), dispatcher, retry_seconds=retry_seconds
    )


class TestRunner:
    async def test_retries_until_telegram_is_reachable(self) -> None:
        down = [TelegramNetworkError(method=GetMe(), message="unreachable") for _ in range(2)]
        session = FakeSession(get_me_errors=down)
        runner = runner_for(session)
        runner.start()

        press = CallbackQuery(
            id="cb1",
            from_user=User(id=ADMIN, is_bot=False, first_name="A"),
            chat_instance="c",
            data="approve:int_1",
        )
        await session.updates.put(Update(update_id=1, callback_query=press))
        answer = await session.eventually(AnswerCallbackQuery)

        assert answer[0].text == "Одобрено"
        assert len(session.of(GetMe)) == 3
        await runner.aclose()

    async def test_rejected_token_stops_retrying(self) -> None:
        session = FakeSession(
            get_me_errors=[TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")]
        )
        runner = runner_for(session)
        runner.start()
        await asyncio.sleep(0.1)

        assert len(session.of(GetMe)) == 1
        await runner.aclose()

    async def test_close_while_waiting_to_retry(self) -> None:
        session = FakeSession(
            get_me_errors=[TelegramNetworkError(method=GetMe(), message="unreachable")]
        )
        runner = runner_for(session, retry_seconds=30)
        runner.start()
        await session.eventually(GetMe)

        async with asyncio.timeout(2):
            await runner.aclose()
        assert len(session.of(GetMe)) == 1

    async def test_close_stops_polling(self) -> None:
        session = FakeSession()
        runner = runner_for(session)
        runner.start()
        await session.eventually(GetMe)

        async with asyncio.timeout(2):
            await runner.aclose()
        await runner.aclose()


@pytest.mark.parametrize("status", list(IntentStatus))
def test_every_status_has_russian_label(status: IntentStatus) -> None:
    assert status_label(str(status)) != str(status)


def test_status_labels_are_distinct() -> None:
    labels = [status_label(str(status)) for status in IntentStatus]

    assert len(set(labels)) == len(labels)
