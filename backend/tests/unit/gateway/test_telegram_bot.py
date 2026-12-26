from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from aiogram import Bot
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramNetworkError,
    TelegramUnauthorizedError,
)
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    GetMe,
    SendMessage,
    SetMyCommands,
    SetMyDescription,
    SetMyShortDescription,
)
from sqlalchemy.exc import OperationalError

from aff.gateway.application.admin.summary import ApprovalStats, ResourceSnapshot, Summary
from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.auth import RecordAuthFailure
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.rate_limit import ANONYMOUS_BURST
from aff.gateway.application.security_events import RecentBypassAttempts
from aff.gateway.domain.entities.audit_event import ChainVerification
from aff.gateway.domain.errors import (
    ConnectorUnavailableError,
    IntentNotFoundError,
    InvalidStateError,
    PolicyChangedError,
    PreviewChangedError,
    RecordDamagedError,
    UpstreamError,
)
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.infrastructure.db.telegram_messages import CardKey
from aff.gateway.infrastructure.notifications.telegram.bot import (
    TelegramBotRunner,
    TelegramDesk,
    build_dispatcher,
    create_bot,
)
from aff.gateway.infrastructure.notifications.telegram.menu import COMMANDS, MAX_LISTED
from tests.fakes.system import DEFAULT_NOW, FixedClock, SeqIdGenerator
from tests.fakes.telegram import BOT_TOKEN, FakeSession, Shown, button_press, command
from tests.fakes.uow import InMemoryUnitOfWorkFactory
from tests.support.telegram import ADMIN, STRANGER, cards, transfer, visible

VERSION = "0123456789abcdef"
APPROVE = f"approve:int_1:{VERSION}"
CARD = 55


def confirm(armed_seconds_ago: float) -> str:
    armed = DEFAULT_NOW - timedelta(seconds=armed_seconds_ago)
    return f"ok:int_1:{VERSION}:{int(armed.timestamp() * 1000):x}"


def summary(**changes: Any) -> Summary:
    values: dict[str, Any] = {
        "agent_requests": 1200,
        "intents": {IntentStatus.PENDING_APPROVAL: 2},
        "operations": {},
        "audit": ChainVerification(valid=True, checked=10),
        "resources": (
            ResourceSnapshot("bank", "accounts", {}),
            ResourceSnapshot("crm", "customers", {}),
        ),
        "approvals": ApprovalStats(3, 2, 1, 0.667, 95.0),
        **changes,
    }
    return Summary(**values)


@dataclass
class World:
    error: Exception | None = None
    needs_second_press: bool = False
    waiting: bool = True
    state: Summary = field(default_factory=summary)
    calls: list[tuple[str, ...]] = field(default_factory=list)
    uow: InMemoryUnitOfWorkFactory = field(default_factory=InMemoryUnitOfWorkFactory)

    async def approve(
        self, intent_id: str, *, by: str, request_id: str | None, preview_version: str | None
    ) -> IntentResult:
        return self._decide("approve", intent_id, by, str(preview_version))

    async def reject(self, intent_id: str, *, by: str, request_id: str | None) -> IntentResult:
        return self._decide("reject", intent_id, by)

    def _decide(self, *call: str) -> IntentResult:
        self.calls.append(call)
        if self.error is not None:
            raise self.error
        return IntentResult(transfer())

    async def confirm_first(self, key: CardKey, message_id: int, version: str) -> bool:
        self.calls.append(("arm", key.intent_id, version))
        return self.needs_second_press

    async def reset_keyboard(self, key: CardKey, message_id: int) -> bool:
        self.calls.append(("back", key.intent_id))
        return self.waiting

    async def bring_down(self, key: CardKey) -> bool:
        self.calls.append(("bring_down", key.intent_id))
        return self.waiting

    async def drop_copy(self, key: CardKey, message_id: int) -> None:
        self.calls.append(("drop_copy", str(message_id)))

    def resume(self, chat_id: int) -> None:
        self.calls.append(("resume", str(chat_id)))

    async def summary(self) -> Summary:
        if self.error is not None:
            raise self.error
        return self.state

    def desk(self, uow: UnitOfWorkFactory | None = None) -> TelegramDesk:
        return TelegramDesk(
            approve=self.approve,
            reject=self.reject,
            cards=cards(),
            desk=self,
            uow=uow or self.uow,
            clock=FixedClock(),
            summary=self.summary,
            recent_bypass=RecentBypassAttempts(self.uow),
            record_auth_failure=RecordAuthFailure(
                self.uow, AuditWriter(FixedClock(), SeqIdGenerator())
            ),
            admin_ids=[ADMIN],
        )

    @property
    def decisions(self) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[0] in ("approve", "reject")]


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def bot(session: FakeSession) -> Bot:
    return create_bot(BOT_TOKEN, session)


class TestPress:
    async def test_ordinary_request_takes_one_press(self, world: World) -> None:
        toast = await world.desk().press(ADMIN, CARD, APPROVE)

        assert (toast.text, toast.alert) == ("Одобрено", False)
        assert world.decisions == [("approve", "int_1", f"telegram:{ADMIN}", VERSION)]
        assert ("drop_copy", str(CARD)) in world.calls

    async def test_risky_request_waits_for_the_second_press(self, world: World) -> None:
        world.needs_second_press = True
        desk = world.desk()

        assert "подтвердите" in (await desk.press(ADMIN, CARD, APPROVE)).text
        assert world.decisions == []

        assert "Слишком быстро" in (await desk.press(ADMIN, CARD, confirm(0.3))).text
        assert world.decisions == []

        assert (await desk.press(ADMIN, CARD, confirm(2))).text == "Одобрено"
        assert world.decisions == [("approve", "int_1", f"telegram:{ADMIN}", VERSION)]

    async def test_rejection_never_asks_twice(self, world: World) -> None:
        world.needs_second_press = True

        assert (await world.desk().press(ADMIN, CARD, "reject:int_1")).text == "Отклонено"
        assert world.decisions == [("reject", "int_1", f"telegram:{ADMIN}")]

    async def test_back_restores_the_buttons(self, world: World) -> None:
        await world.desk().press(ADMIN, CARD, "back:int_1")

        assert world.calls == [("back", "int_1")]

    async def test_back_on_a_decided_copy_removes_it(self, world: World) -> None:
        world.waiting = False
        toast = await world.desk().press(ADMIN, CARD, "back:int_1")

        assert "уже не ждёт" in toast.text
        assert ("drop_copy", str(CARD)) in world.calls

    async def test_card_from_the_list(self, world: World) -> None:
        assert (await world.desk().press(ADMIN, CARD, "card:int_1")).text == ""

        world.waiting = False
        assert "уже не ждёт" in (await world.desk().press(ADMIN, CARD, "card:int_1")).text
        assert world.decisions == []

    @pytest.mark.parametrize("data", [APPROVE, confirm(5), "reject:int_1", "card:int_1", "junk"])
    async def test_stranger_is_refused_and_audited(self, world: World, data: str) -> None:
        toast = await world.desk().press(STRANGER, CARD, data)

        assert (toast.text, toast.alert) == ("Нет прав на решение", True)
        assert world.calls == []
        record = world.uow.store.audit[0].event
        assert str(record.event) == "auth_failed"
        assert record.data["subject"] == f"telegram:{STRANGER}"

    async def test_flood_from_a_stranger_does_not_fill_the_journal(self, world: World) -> None:
        desk = world.desk()
        for _ in range(50):
            assert "Нет прав" in (await desk.press(STRANGER, CARD, APPROVE)).text
            await desk.pending(STRANGER)

        assert ANONYMOUS_BURST <= len(world.uow.store.audit) <= ANONYMOUS_BURST + 5

    @pytest.mark.parametrize("name", ["/pending", "/status", "/start", "/help", "/id"])
    async def test_flood_from_a_stranger_is_not_answered(
        self, world: World, bot: Bot, session: FakeSession, name: str
    ) -> None:
        dispatcher = build_dispatcher(world.desk())
        for number in range(ANONYMOUS_BURST * 2):
            await dispatcher.feed_update(bot, command(number, name, user_id=STRANGER))
        assert ANONYMOUS_BURST <= len(session.messages(STRANGER)) <= ANONYMOUS_BURST + 5

        await dispatcher.feed_update(bot, command(1000, name, user_id=ADMIN))
        assert len(session.messages(ADMIN)) == 1

    @pytest.mark.parametrize("data", [APPROVE, "reject:int_1"])
    @pytest.mark.parametrize(
        "error",
        [
            TelegramNetworkError(method=GetMe(), message="timeout"),
            ClientDecodeError("no JSON", ValueError(), "<html>"),
            OperationalError("select", {}, Exception("database is locked")),
        ],
    )
    async def test_decision_is_reported_even_if_the_copy_stays(
        self, world: World, monkeypatch: pytest.MonkeyPatch, data: str, error: Exception
    ) -> None:
        async def fail(*_: object) -> None:
            raise error

        monkeypatch.setattr(world, "drop_copy", fail)
        toast = await world.desk().press(ADMIN, CARD, data)

        assert toast.text in ("Одобрено", "Отклонено")
        assert len(world.decisions) == 1

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (IntentNotFoundError(), "Заявка не найдена"),
            (InvalidStateError("x", {"from": "rejected"}), "(отклонена)"),
            (InvalidStateError("x", {"status": "cancelled"}), "(отозвана агентом)"),
            (InvalidStateError("x", {}), "(решена)"),
            (PolicyChangedError(), "Правила изменились"),
            (PreviewChangedError(details={"would_succeed": True}), "карточка сейчас обновится"),
            (
                PreviewChangedError(
                    details={"would_succeed": False, "error": "insufficient_funds"}
                ),
                "не пройдёт: на счёте не хватает денег",
            ),
            (
                PreviewChangedError(details={"would_succeed": False, "error": "chaos_error"}),
                "не пройдёт: система вернула ошибку (chaos_error)",
            ),
            (PreviewChangedError(details={"would_succeed": False}), "причина неизвестна"),
            (ConnectorUnavailableError(), "Система не отвечает"),
            (UpstreamError(), "Система не отвечает"),
        ],
    )
    async def test_refusal_is_explained(
        self, world: World, error: Exception, expected: str
    ) -> None:
        world.error = error
        toast = await world.desk().press(ADMIN, CARD, APPROVE)

        assert expected in toast.text
        assert toast.alert
        assert len(toast.text) <= 200

    @pytest.mark.parametrize("data", ["drop:table", "approve:int_1", None])
    async def test_button_of_an_old_card(self, world: World, data: str | None) -> None:
        toast = await world.desk().press(ADMIN, CARD, data)

        assert "/pending" in toast.text
        assert world.calls == []


class TestDispatcher:
    async def press(self, world: World, bot: Bot, data: str) -> AnswerCallbackQuery:
        update = button_press(1, data, user_id=ADMIN, message_id=CARD)
        await build_dispatcher(world.desk()).feed_update(bot, update)
        assert isinstance(bot.session, FakeSession)
        (answer,) = bot.session.of(AnswerCallbackQuery)
        assert isinstance(answer, AnswerCallbackQuery)
        return answer

    async def test_press_is_answered(self, world: World, bot: Bot) -> None:
        answer = await self.press(world, bot, APPROVE)

        assert (answer.callback_query_id, answer.text) == ("cb1", "Одобрено")

    async def test_unexpected_error_asks_to_retry(self, world: World, bot: Bot) -> None:
        world.error = RuntimeError("database is locked")
        answer = await self.press(world, bot, APPROVE)

        assert (answer.text, answer.show_alert) == ("Ошибка шлюза, попробуйте ещё раз", True)

    @pytest.mark.parametrize(
        "data", [APPROVE, confirm(5), "reject:int_1", "back:int_1", "card:int_1"]
    )
    async def test_damaged_record_is_named(
        self, world: World, bot: Bot, monkeypatch: pytest.MonkeyPatch, data: str
    ) -> None:
        async def unreadable(*_: object) -> bool:
            raise RecordDamagedError

        world.error = RecordDamagedError()
        for method in ("confirm_first", "reset_keyboard", "bring_down"):
            monkeypatch.setattr(world, method, unreadable)
        answer = await self.press(world, bot, data)

        assert "Запись в базе повреждена" in str(answer.text)
        assert answer.show_alert
        assert len(str(answer.text)) <= 200

    async def list_page(self, world: World, bot: Bot, user_id: int) -> tuple[Any, list[Any]]:
        assert isinstance(bot.session, FakeSession)
        bot.session.chat[user_id, CARD] = Shown(user_id, CARD, "list", None)
        update = button_press(1, "page:1", user_id=user_id, message_id=CARD)
        await build_dispatcher(world.desk()).feed_update(bot, update)
        (answer,) = bot.session.of(AnswerCallbackQuery)
        return answer, bot.session.of(EditMessageText)

    async def test_list_turns_over_in_place(self, world: World, bot: Bot) -> None:
        many = [transfer(f"int_{n:06d}") for n in range(MAX_LISTED + 2)]
        async with world.uow() as tx:
            for intent in many:
                await tx.intents.add(intent)
            await tx.commit()

        answer, (page,) = await self.list_page(world, bot, ADMIN)

        assert answer.text is None
        assert page.message_id == CARD
        assert "Показаны 9–10 из 10" in page.text
        assert world.calls == []

    async def test_list_is_closed_to_a_stranger(self, world: World, bot: Bot) -> None:
        answer, pages = await self.list_page(world, bot, STRANGER)

        assert (answer.show_alert, pages) == (True, [])
        assert world.uow.events() == ["auth_failed"]

    async def test_messages_of_the_bot_are_paced(self, bot: Bot, session: FakeSession) -> None:
        started = time.monotonic()
        await asyncio.gather(*(bot.send_message(n, "x") for n in range(11)))

        assert time.monotonic() - started >= 10 / 30
        assert len(session.of(SendMessage)) == 11

    async def test_bypass_details_to_a_blocked_chat(self, world: World) -> None:
        bot = create_bot(BOT_TOKEN, FakeSession(forbidden=frozenset({ADMIN})))
        answer = await self.press(world, bot, "bypass:show")

        assert answer.show_alert is True
        assert "/start" in str(answer.text)


class TestCommands:
    async def ask(self, world: World, text: str, user_id: int = ADMIN) -> list[str]:
        session = FakeSession()
        await build_dispatcher(world.desk()).feed_update(
            create_bot(BOT_TOKEN, session), command(1, text, user_id=user_id)
        )
        return [visible(m.text) for m in session.of(SendMessage)]

    async def test_status_when_everything_works(self, world: World) -> None:
        (text,) = await self.ask(world, "/status")

        assert text.startswith("✅ Всё работает")
        for part in ("Ждут решения: 2", "Банк: отвечает", "Журнал: цел", "Запросов агента"):
            assert part in text
        assert "одобрено 2, отклонено 1, обычно решаете за 2 мин" in text

    @pytest.mark.parametrize(
        ("changes", "expected"),
        [
            ({"operations": {OperationStatus.UNKNOWN: 1}}, "Исход неизвестен: 1"),
            ({"operations": {OperationStatus.ROLLBACK_FAILED: 2}}, "Откат не удался: 2"),
            ({"audit": ChainVerification(valid=False, checked=3)}, "нарушен"),
            (
                {
                    "resources": (
                        ResourceSnapshot("bank", "accounts", None, "timeout"),
                        ResourceSnapshot("bank", "transfers", {}),
                    )
                },
                "Банк: ❗ не отвечает",
            ),
        ],
    )
    async def test_status_names_the_trouble(
        self, world: World, changes: dict[str, Any], expected: str
    ) -> None:
        world.state = summary(**changes)
        (text,) = await self.ask(world, "/status")

        assert text.startswith("⚠️ Нужно внимание")
        assert expected in text

    async def test_pending_lists_only_live_requests_nearest_first(self, world: World) -> None:
        soon = transfer("int_000002", expires_at=DEFAULT_NOW + timedelta(minutes=2))
        overdue = transfer("int_000003", expires_at=DEFAULT_NOW - timedelta(seconds=1))
        async with world.uow() as tx:
            for intent in (transfer(), soon, overdue):
                await tx.intents.add(intent)
            await tx.commit()

        (text,) = await self.ask(world, "/pending")

        assert "2 заявки ждут решения" in text
        assert text.index(soon.binding_code) < text.index(transfer().binding_code)
        assert overdue.binding_code not in text

    @pytest.mark.parametrize("name", ["/pending", "/status"])
    async def test_stranger_learns_nothing_and_is_audited(self, world: World, name: str) -> None:
        (text,) = await self.ask(world, name, user_id=STRANGER)

        assert "У вас нет доступа" in text
        assert str(STRANGER) in text
        assert world.uow.events() == ["auth_failed"]
        assert world.uow.store.audit[0].event.data["path"] == f"command:{name[1:]}"

    async def test_start_reopens_the_chat(self, world: World) -> None:
        (text,) = await self.ask(world, "/start")
        (stranger,) = await self.ask(world, "/start", user_id=STRANGER)

        assert str(ADMIN) in text
        assert "/pending" in text
        assert "TELEGRAM_ADMIN_CHAT_IDS" in stranger
        assert world.calls == [("resume", str(ADMIN))]

    async def test_help_explains_the_marks(self, world: World) -> None:
        (text,) = await self.ask(world, "/help")
        assert "задание могли подменить" in text

    @pytest.mark.parametrize("text", ["одобрить", "/foo", "/approve int_1", "да"])
    async def test_anything_else_points_to_the_buttons(self, world: World, text: str) -> None:
        assert await self.ask(world, text) == [
            "Решения — кнопками под карточкой. /pending — что ждёт"
        ]
        assert await self.ask(world, text, user_id=STRANGER) == []
        assert world.decisions == []

    @pytest.mark.parametrize("text", ["/PENDING", "/Pending"])
    async def test_command_works_in_any_case(self, world: World, text: str) -> None:
        (reply,) = await self.ask(world, text)
        assert "Ничего не ждёт решения" in reply

    async def test_failure_is_reported(self, world: World) -> None:
        world.error = RuntimeError("database is locked")
        (text,) = await self.ask(world, "/status")
        assert "Шлюз не смог ответить" in text

    async def test_group_gets_no_answer(self, world: World, bot: Bot, session: FakeSession) -> None:
        update = command(1, "/pending", user_id=ADMIN, chat_type="group")
        await build_dispatcher(world.desk()).feed_update(bot, update)

        assert session.of(SendMessage) == []


def runner_for(session: FakeSession, retry_seconds: float = 0.01) -> TelegramBotRunner:
    return TelegramBotRunner(
        create_bot(BOT_TOKEN, session),
        build_dispatcher(World().desk()),
        retry_seconds=retry_seconds,
    )


class TestRunner:
    async def test_retries_until_telegram_is_reachable(self) -> None:
        down = [TelegramNetworkError(method=GetMe(), message="unreachable") for _ in range(2)]
        session = FakeSession(get_me_errors=down)
        runner = runner_for(session)
        runner.start()

        await session.updates.put(button_press(1, APPROVE, user_id=ADMIN, message_id=CARD))
        answer = await session.eventually(AnswerCallbackQuery)

        assert answer[0].text == "Одобрено"
        assert len(session.of(GetMe)) == 3
        await runner.aclose()

    async def test_profile_is_published_only_when_it_differs(self) -> None:
        session = FakeSession()
        writes = (SetMyCommands, SetMyDescription, SetMyShortDescription)
        for _ in range(2):
            runner = runner_for(session)
            runner.start()
            await session.updates.put(button_press(1, APPROVE, user_id=ADMIN, message_id=CARD))
            await session.eventually(AnswerCallbackQuery)
            session.calls = [c for c in session.calls if not isinstance(c, AnswerCallbackQuery)]
            await runner.aclose()

        assert [len(session.of(kind)) for kind in writes] == [1, 1, 1]
        assert [(c.command, c.description) for c in session.commands] == [
            (c.command, c.description) for c in COMMANDS
        ]
        assert 0 < len(session.descriptions["short"]) <= 120
        assert 0 < len(session.descriptions["long"]) <= 512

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
