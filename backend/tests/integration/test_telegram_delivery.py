from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.methods import EditMessageReplyMarkup, EditMessageText, SendMessage
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.infrastructure.db.migrate import upgrade
from aff.gateway.infrastructure.db.session import create_engine
from aff.gateway.infrastructure.db.telegram_messages import CardKey, SentCard, SqlTelegramMessages
from aff.gateway.infrastructure.db.uow import SqlUnitOfWorkFactory
from aff.gateway.infrastructure.notifications.telegram import notifier as notifier_module
from aff.gateway.infrastructure.notifications.telegram.bot import create_bot
from aff.gateway.infrastructure.notifications.telegram.notifier import TelegramNotifier
from tests.fakes.system import FixedClock
from tests.fakes.telegram import BOT_TOKEN, FakeSession, Shown
from tests.fakes.uow import TEST_AUDIT_CHAIN
from tests.support.telegram import ADMIN, SECOND_ADMIN, cards, tainted, transfer
from tests.unit.gateway.test_telegram_bot import World

SEND = SendMessage(chat_id=ADMIN, text="x")
OFFLINE = TelegramNetworkError(method=SEND, message="unreachable")
KEY = CardKey("int_000001", ADMIN)


def _balance(intent: Intent, before: str, after: str) -> Preview:
    return replace(
        intent.preview,
        before={"ACC-1001": {"balance": before}},
        after={"ACC-1001": {"balance": after}},
        diff=(DiffItem("ACC-1001.balance", before, after),),
    )


@dataclass
class Desk:
    """Шлюз без HTTP: база, заявки и доставка в поддельный Telegram."""

    path: Path
    engine: AsyncEngine
    clock: FixedClock
    session: FakeSession

    @property
    def store(self) -> SqlTelegramMessages:
        return SqlTelegramMessages(self.engine)

    def notifier(self, *chats: int, **options: Any) -> TelegramNotifier:
        store = options.pop("store", self.store)
        bot = create_bot(BOT_TOKEN, self.session)
        return TelegramNotifier(bot, chats or (ADMIN,), store, cards(), self.clock, **options)

    async def add(self, *intents: Intent) -> None:
        async with SqlUnitOfWorkFactory(self.engine, TEST_AUDIT_CHAIN)() as tx:
            for intent in intents:
                await tx.intents.add(intent)
            await tx.commit()

    async def change(self, intent: Intent, **changes: Any) -> Intent:
        """Меняет заявку в обход уведомлений."""
        self.clock.advance(1)
        changed = replace(intent, updated_at=self.clock.now(), **changes)
        async with SqlUnitOfWorkFactory(self.engine, TEST_AUDIT_CHAIN)() as tx:
            await tx.intents.save(changed)
            await tx.commit()
        return changed

    def shown(self, chat_id: int = ADMIN) -> list[str]:
        return [m.text for m in self.session.messages(chat_id)]


@pytest.fixture
async def desk(tmp_path: Path) -> AsyncIterator[Desk]:
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db"
    upgrade(url)
    engine = create_engine(url)
    yield Desk(tmp_path / "gateway.db", engine, FixedClock(), FakeSession())
    await engine.dispose()


class TestCards:
    async def test_every_admin_gets_one_card_and_sees_the_decision(self, desk: Desk) -> None:
        notifier = desk.notifier(ADMIN, SECOND_ADMIN)
        intent = transfer()
        await desk.add(intent)

        for _ in range(3):
            await notifier.sync()
        assert [len(desk.shown(chat)) for chat in (ADMIN, SECOND_ADMIN)] == [1, 1]

        await desk.change(
            intent,
            status=IntentStatus.APPROVED,
            decided_by=f"telegram:{SECOND_ADMIN}",
            decided_at=desk.clock.now(),
        )
        for _ in range(2):
            await notifier.sync()

        assert "одобрил администратор 1002" in desk.shown()[0]
        assert "одобрили вы" in desk.shown(SECOND_ADMIN)[0]
        assert all(m.markup is None for m in desk.session.chat.values())
        assert len(desk.session.of(EditMessageText)) == 2

    async def test_card_lost_to_a_network_failure_is_sent_later(self, desk: Desk) -> None:
        desk.session.errors = [OFFLINE]
        await desk.add(transfer())
        notifier = desk.notifier()

        with pytest.raises(TelegramNetworkError):
            await notifier.sync()
        assert desk.shown() == []

        await notifier.sync()
        assert len(desk.shown()) == 1

    async def test_restart_catches_up_with_requests_and_decisions(self, desk: Desk) -> None:
        first, second = transfer(), transfer("int_000002")
        await desk.add(first)
        await desk.notifier().sync()
        await desk.change(first, status=IntentStatus.EXPIRED)
        await desk.add(second)

        await desk.notifier().sync()

        assert "Истекло без решения" in desk.shown()[0]
        assert second.binding_code in desk.shown()[1]

    async def test_request_decided_before_delivery_sends_nothing(self, desk: Desk) -> None:
        await desk.add(transfer(status=IntentStatus.REJECTED))
        await desk.notifier().sync()

        assert desk.shown() == []

    async def test_overdue_request_is_not_sent(self, desk: Desk) -> None:
        await desk.add(transfer())
        desk.clock.advance(10 * 60)
        await desk.notifier().sync()

        assert desk.shown() == []

    async def test_failed_rollback_shows_in_the_same_card(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        await desk.change(intent, status=IntentStatus.EXECUTED)
        now = desk.clock.now()
        operation = Operation.start(
            id="op_1", intent_id=intent.id, action=intent.action, params=intent.params, now=now
        )
        operation.mark_executed(now, external_ref=None, result={}, compensation_data={})
        factory = SqlUnitOfWorkFactory(desk.engine, TEST_AUDIT_CHAIN)
        async with factory() as tx:
            await tx.operations.add(operation)
            await tx.commit()
        await notifier.sync()
        assert "Исполнено" in desk.shown()[0]

        # Меняется только операция, строка заявки прежняя.
        operation.start_rollback(now)
        operation.mark_rollback_failed(now, {"error": "state_changed"})
        async with factory() as tx:
            await tx.operations.save(operation)
            await tx.commit()
        await notifier.sync()

        assert "Откат не удался" in desk.shown()[0]
        assert "данные изменил кто-то ещё" in desk.shown()[0]

    async def test_failed_edit_is_repeated(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        await desk.change(intent, status=IntentStatus.REJECTED)
        desk.session.errors = [OFFLINE]

        with pytest.raises(TelegramNetworkError):
            await notifier.sync()
        await notifier.sync()

        assert "Отклонено" in desk.shown()[0]

    async def test_changed_request_is_redrawn_in_place(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        fresh = replace(intent.preview, would_succeed=False, error="insufficient_funds")
        await desk.change(intent, preview=fresh)
        await notifier.sync()

        (card,) = desk.session.messages(ADMIN)
        assert "Данные изменились" in card.text
        assert card.data("approve").endswith(fresh.version)

    async def test_deleted_card_comes_back_while_the_request_waits(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        desk.session.chat.clear()
        await desk.change(intent, preview=replace(intent.preview, error="x"))

        for _ in range(2):
            await notifier.sync()

        assert len(desk.shown()) == 1

    async def test_failed_save_does_not_send_a_second_card(self, desk: Desk) -> None:
        class Locked(SqlTelegramMessages):
            failures = 1

            async def save(self, key: CardKey, card: SentCard) -> None:
                if self.failures:
                    self.failures -= 1
                    raise OperationalError("INSERT", {}, Exception("database is locked"))
                await super().save(key, card)

        await desk.add(transfer())
        notifier = desk.notifier(store=Locked(desk.engine))

        with pytest.raises(OperationalError):
            await notifier.sync()
        for _ in range(2):
            await notifier.sync()

        assert len(desk.session.of(SendMessage)) == 1

    async def test_blocked_chat_does_not_delay_the_other(self, desk: Desk) -> None:
        desk.session.forbidden = frozenset({ADMIN})
        await desk.add(transfer(), transfer("int_000002"))
        notifier = desk.notifier(ADMIN, SECOND_ADMIN)

        for _ in range(3):
            await notifier.sync()
        assert len(desk.shown(SECOND_ADMIN)) == 2
        # После отказа в закрытый чат не пишут до resume.
        assert len([m for m in desk.session.of(SendMessage) if m.chat_id == ADMIN]) == 1

        desk.session.forbidden = frozenset()
        notifier.resume(ADMIN)
        await notifier.sync()
        assert len(desk.shown()) == 2

    @pytest.mark.parametrize(
        "error",
        [
            TelegramServerError(method=SEND, message="Bad Gateway"),
            ClientDecodeError("Failed to decode object", ValueError(), "<html>502</html>"),
        ],
    )
    async def test_server_error_pauses_only_its_card(
        self, desk: Desk, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        monkeypatch.setattr(notifier_module, "SERVER_ERROR_PAUSE_SECONDS", 0.0)
        desk.session.errors = [error]
        await desk.add(transfer(), transfer("int_000002"))
        notifier = desk.notifier()

        await notifier.sync()
        assert len(desk.shown()) == 1

        await notifier.sync()
        assert len(desk.shown()) == 2

    async def test_rejected_markup_falls_back_to_plain_text(self, desk: Desk) -> None:
        desk.session.reject_html = True
        await desk.add(transfer(reason="<b>"))
        await desk.notifier().sync()

        (card,) = desk.session.messages(ADMIN)
        assert "<blockquote>" not in card.text
        assert "2\u00a0000" in card.text
        assert card.data("reject") == "reject:int_000001"

    async def test_worker_waits_out_the_rate_limit(self, desk: Desk) -> None:
        desk.session.errors = [
            TelegramRetryAfter(method=SEND, message="Too Many Requests", retry_after=0)
            for _ in range(3)
        ]
        await desk.add(transfer())
        notifier = desk.notifier(sync_seconds=60)
        notifier.start()

        await desk.session.eventually(SendMessage, count=4)
        await notifier.aclose()

        assert len(desk.shown()) == 1

    async def test_rate_limit_is_respected(self, desk: Desk) -> None:
        desk.session.errors = [
            TelegramRetryAfter(method=SEND, message="Too Many Requests", retry_after=30)
        ]
        await desk.add(transfer())
        notifier = desk.notifier(sync_seconds=0.01)
        notifier.start()
        await desk.session.eventually(SendMessage)
        await notifier.notify_pending(transfer())
        await asyncio.sleep(0.1)

        assert len(desk.session.of(SendMessage)) == 1
        async with asyncio.timeout(2):
            await notifier.aclose()

    async def test_rate_limit_of_one_chat_does_not_stop_the_other(
        self, desk: Desk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        desk.session.errors = [
            TelegramRetryAfter(method=SEND, message="Too Many Requests", retry_after=3600)
        ]
        await desk.add(transfer(), transfer("int_000002"))
        notifier = desk.notifier(ADMIN, SECOND_ADMIN)
        await notifier.sync()

        assert [len(desk.shown(chat)) for chat in (ADMIN, SECOND_ADMIN)] == [0, 2]
        # /start не снимает паузу, которую назначил Telegram.
        notifier.resume(ADMIN)
        await notifier.sync()
        assert desk.shown() == []

        after = SimpleNamespace(monotonic=lambda: time.monotonic() + 3600)
        monkeypatch.setattr(notifier_module, "time", after)
        await notifier.sync()
        assert len(desk.shown()) == 2

    async def test_worker_wakes_when_the_pause_ends(self, desk: Desk) -> None:
        desk.session.errors = [
            TelegramRetryAfter(method=SEND, message="Too Many Requests", retry_after=1)
        ]
        await desk.add(transfer())
        notifier = desk.notifier(sync_seconds=3600)
        notifier.start()

        await desk.session.until(lambda: len(desk.shown()) == 1, 30)
        await notifier.aclose()

    async def test_stopped_reconciliation_redraws_the_card(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        await desk.change(intent, status=IntentStatus.UNKNOWN)
        operation = Operation.start(
            id="op_1",
            intent_id=intent.id,
            action=intent.action,
            params=intent.params,
            now=desk.clock.now(),
        )
        operation.mark_unknown(desk.clock.now())
        factory = SqlUnitOfWorkFactory(desk.engine, TEST_AUDIT_CHAIN)
        async with factory() as tx:
            await tx.operations.add(operation)
            await tx.commit()
        await notifier.sync()
        assert "шлюз перепроверяет" in desk.shown()[0]

        operation.close_reconcile(desk.clock.now())
        async with factory() as tx:
            await tx.operations.save(operation)
            await tx.commit()
        await notifier.sync()
        assert "Сверка остановлена" in desk.shown()[0]

        edits = len(desk.session.of(EditMessageText))
        await notifier.sync()
        assert len(desk.session.of(EditMessageText)) == edits

    async def test_new_request_wakes_the_worker(self, desk: Desk) -> None:
        notifier = desk.notifier(sync_seconds=60)
        notifier.start()
        await asyncio.sleep(0.05)
        await desk.add(transfer())
        await notifier.notify_pending(transfer())

        await desk.session.eventually(SendMessage)
        await notifier.aclose()

    async def test_unsupported_error_does_not_stop_other_cards(self, desk: Desk) -> None:
        desk.session.errors = [
            TelegramBadRequest(method=SEND, message="BUTTON_URL_INVALID") for _ in range(2)
        ]
        await desk.add(transfer(), transfer("int_000002"))
        await desk.notifier().sync()

        assert len(desk.shown()) == 1


def test_upgrade_redraws_only_waiting_cards(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db"
    upgrade(url, "0004")
    with closing(sqlite3.connect(tmp_path / "gateway.db", autocommit=True)) as conn:
        for intent_id, status in (("int_1", "pending_approval"), ("int_2", "rejected")):
            conn.execute(
                "INSERT INTO intents (id, agent_id, action, params_json, params_hash, status,"
                " decision_json, preview_json, risk_json, created_at, updated_at)"
                " VALUES (?, 'a', 'bank.transfer', '{}', 'h', ?, '{}', '{}', '{}', 't', 't')",
                (intent_id, status),
            )
            conn.execute("INSERT INTO telegram_messages VALUES (?, 1, 1)", (intent_id,))
    upgrade(url)
    with closing(sqlite3.connect(tmp_path / "gateway.db")) as conn:
        shown = dict(conn.execute("SELECT intent_id, shown FROM telegram_messages"))
    assert shown == {"int_1": "", "int_2": "rejected||t"}


async def test_list_covers_more_requests_than_one_read(desk: Desk) -> None:
    await desk.add(*(transfer(f"int_{n:06d}") for n in range(230)))
    uow = SqlUnitOfWorkFactory(desk.engine, TEST_AUDIT_CHAIN)

    reply = await World().desk(uow).pending(ADMIN)

    assert reply is not None
    assert "230 заявок ждут решения" in reply.text


@pytest.mark.parametrize(
    ("damaged", "total", "expected"),
    [
        (1, 2, "Ещё 1 заявка повреждена в базе и не показана, проверьте журнал"),
        (2, 3, "Ещё 2 заявки повреждены в базе и не показаны, проверьте журнал"),
        (205, 206, "Ещё 205 заявок повреждены в базе и не показаны, проверьте журнал"),
        (1, 1, "1 заявка повреждена в базе и не показана, проверьте журнал"),
        (0, 1, None),
    ],
)
async def test_list_counts_damaged_requests(
    desk: Desk, damaged: int, total: int, expected: str | None
) -> None:
    await desk.add(*(transfer(f"int_{n:06d}") for n in range(1, total + 1)))
    async with desk.engine.begin() as connection:
        await connection.exec_driver_sql(
            "UPDATE intents SET created_at = 'zzz' WHERE id <= ?", (f"int_{damaged:06d}",)
        )

    reply = await World().desk(SqlUnitOfWorkFactory(desk.engine, TEST_AUDIT_CHAIN)).pending(ADMIN)

    assert reply is not None
    assert "Ничего не ждёт" not in reply.text
    assert ("1 заявка ждёт решения" in reply.text) == (total > damaged)
    if expected is None:
        assert "повреждена" not in reply.text
    else:
        assert expected in reply.text.split("\n\n")


class TestSecondPress:
    async def test_keyboard_changes_only_for_a_risky_request(self, desk: Desk) -> None:
        plain, risky = transfer(), transfer("int_000002", decision=tainted())
        await desk.add(plain, risky)
        notifier = desk.notifier()
        await notifier.sync()
        first, second = desk.session.messages(ADMIN)

        assert not await notifier.confirm_first(KEY, first.message_id, plain.preview.version)
        key = CardKey(risky.id, ADMIN)
        assert not await notifier.confirm_first(key, second.message_id, "0" * 16)
        assert await notifier.confirm_first(key, second.message_id, risky.preview.version)
        assert second.data("ok").startswith(f"ok:{risky.id}:{risky.preview.version}:")

        await notifier.reset_keyboard(key, second.message_id)
        assert second.data("approve") == f"approve:{risky.id}:{risky.preview.version}"

    async def armed(self, desk: Desk) -> tuple[Intent, TelegramNotifier, Shown]:
        """Рискованная карточка после первого нажатия."""
        intent, notifier = transfer(decision=tainted()), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        (card,) = desk.session.messages(ADMIN)
        assert await notifier.confirm_first(KEY, card.message_id, intent.preview.version)
        return intent, notifier, card

    async def test_buttons_never_get_ahead_of_the_text(self, desk: Desk) -> None:
        intent, notifier, card = await self.armed(desk)
        fresh = _balance(intent, "3000.00", "1000.00")
        await desk.change(intent, preview=fresh)

        assert not await notifier.confirm_first(KEY, card.message_id, intent.preview.version)
        assert await notifier.reset_keyboard(KEY, card.message_id)
        assert card.data("approve").endswith(fresh.version)
        assert "3\u00a0000 → <b>1\u00a0000</b>" in card.text
        assert "Данные изменились" in card.text

        edits = len(desk.session.of(EditMessageText))
        await notifier.sync()
        assert len(desk.session.of(EditMessageText)) == edits

    async def test_failed_redraw_leaves_only_the_old_buttons(self, desk: Desk) -> None:
        intent, notifier, card = await self.armed(desk)
        await desk.change(intent, preview=_balance(intent, "3000.00", "1000.00"))
        old_text, old_button = card.text, card.data("ok")
        desk.session.errors = [ClientDecodeError("Failed to decode object", ValueError(), "")]

        with pytest.raises(ClientDecodeError):
            await notifier.reset_keyboard(KEY, card.message_id)

        assert (card.text, card.data("ok")) == (old_text, old_button)
        assert intent.preview.version in old_button

    async def test_only_whole_cards_are_edited(self, desk: Desk) -> None:
        _, notifier, card = await self.armed(desk)
        await notifier.reset_keyboard(KEY, card.message_id)

        assert desk.session.of(EditMessageReplyMarkup) == []

    async def test_back_on_an_uncounted_copy_shows_fresh_data(self, desk: Desk) -> None:
        desk.session.lost_replies = [OFFLINE]
        intent, notifier = transfer(decision=tainted()), desk.notifier()
        await desk.add(intent)
        with pytest.raises(TelegramNetworkError):
            await notifier.sync()
        await notifier.sync()
        copy, known = desk.session.messages(ADMIN)
        fresh = _balance(intent, "3000.00", "1000.00")
        await desk.change(intent, preview=fresh)

        await notifier.reset_keyboard(KEY, copy.message_id)
        assert copy.data("approve").endswith(fresh.version)
        assert "3\u00a0000" in copy.text

        # Перерисовка копии не отмечает учтённую карточку обновлённой.
        await notifier.sync()
        assert "3\u00a0000" in known.text

    async def test_decided_request_does_not_get_its_buttons_back(self, desk: Desk) -> None:
        intent, notifier = transfer(decision=tainted()), desk.notifier()
        await desk.add(intent)
        await notifier.sync()
        (card,) = desk.session.messages(ADMIN)
        await desk.change(intent, status=IntentStatus.EXPIRED)
        await notifier.sync()

        assert not await notifier.reset_keyboard(KEY, card.message_id)
        assert not await notifier.confirm_first(KEY, card.message_id, intent.preview.version)
        assert card.markup is None

    async def test_card_moves_down_from_the_list(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(intent, transfer("int_000002"))
        await notifier.sync()
        old = desk.session.messages(ADMIN)[0].message_id

        assert await notifier.bring_down(KEY)
        await notifier.sync()

        messages = desk.session.messages(ADMIN)
        assert len(messages) == 2
        assert intent.binding_code in messages[-1].text
        assert old not in [m.message_id for m in messages]

        await desk.change(intent, status=IntentStatus.EXPIRED)
        assert not await notifier.bring_down(KEY)

    async def test_copy_after_a_lost_reply_is_removed_by_the_decision(self, desk: Desk) -> None:
        desk.session.lost_replies = [OFFLINE]
        await desk.add(transfer())
        notifier = desk.notifier()
        with pytest.raises(TelegramNetworkError):
            await notifier.sync()
        await notifier.sync()
        copy, known = desk.session.messages(ADMIN)

        await notifier.drop_copy(KEY, known.message_id)
        assert len(desk.shown()) == 2
        await notifier.drop_copy(KEY, copy.message_id)
        assert desk.session.messages(ADMIN) == [known]


class TestReminder:
    async def test_comes_once_and_leaves_with_the_decision(self, desk: Desk) -> None:
        intent = transfer()
        notifier = desk.notifier(remind_before=timedelta(minutes=3))
        await desk.add(intent)
        await notifier.sync()
        desk.clock.advance(6 * 60)
        await notifier.sync()
        assert len(desk.shown()) == 1

        desk.clock.advance(60)
        for _ in range(2):
            await notifier.sync()
        card, reminder = desk.session.messages(ADMIN)
        assert "ещё 3 мин" in reminder.text
        assert reminder.reply_to == card.message_id
        assert not reminder.silent

        await desk.change(intent, status=IntentStatus.REJECTED)
        await notifier.sync()
        assert desk.session.messages(ADMIN) == [card]

    async def test_card_that_came_late_needs_no_reminder(self, desk: Desk) -> None:
        notifier = desk.notifier(remind_before=timedelta(minutes=3))
        await desk.add(transfer())
        desk.clock.advance(8 * 60)
        for _ in range(2):
            await notifier.sync()

        assert len(desk.shown()) == 1

    async def test_can_be_turned_off(self, desk: Desk) -> None:
        notifier = desk.notifier()
        await desk.add(transfer())
        await notifier.sync()
        desk.clock.advance(9 * 60)
        await notifier.sync()

        assert len(desk.shown()) == 1


class TestAlerts:
    async def test_alert_survives_a_network_failure_and_a_restart(self, desk: Desk) -> None:
        notifier = desk.notifier(ADMIN, SECOND_ADMIN)
        await notifier.notify_alert("Откат не удался", {"error": "state_changed"})
        desk.session.errors = [OFFLINE]
        with pytest.raises(TelegramNetworkError):
            await notifier.sync()

        for _ in range(2):
            await desk.notifier(ADMIN, SECOND_ADMIN).sync()

        assert [len(desk.shown(chat)) for chat in (ADMIN, SECOND_ADMIN)] == [1, 1]
        assert "Откат не удался" in desk.shown()[0]

    async def test_alert_names_the_operation(self, desk: Desk) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(replace(intent, status=IntentStatus.EXECUTED))
        await notifier.notify_alert("Откат не выполнен", {"error": "x", "intent_id": intent.id})
        await notifier.notify_alert("Откат не выполнен", {"error": "x", "intent_id": "int_gone"})
        await notifier.sync()

        known, gone = desk.shown()
        assert "Перевод 2\u00a0000: Operations (ACC-1001) → Payroll (ACC-1002)" in known
        assert f"код <code>{intent.binding_code}</code>" in known
        assert "Откат не выполнен" in gone

    @pytest.mark.parametrize(
        "damage",
        [
            "UPDATE intents SET created_at = 'zzz'",
            "UPDATE intents SET preview_json = '['",
            "UPDATE intents SET params_json = '{}'",
            'UPDATE intents SET params_json = \'{"amount": {"x": 1}, "to_account": null}\'',
            'UPDATE intents SET params_json = \'{"amount": "много"}\'',
            "UPDATE intents SET action = 'нет такого'",
        ],
    )
    async def test_alert_about_a_damaged_request_is_delivered(
        self, desk: Desk, damage: str
    ) -> None:
        intent, notifier = transfer(), desk.notifier()
        await desk.add(replace(intent, status=IntentStatus.EXECUTED))
        async with desk.engine.begin() as connection:
            await connection.exec_driver_sql(damage)
        await notifier.notify_alert("Журнал и база расходятся", {"intent_id": intent.id})
        await notifier.sync()

        [alert] = desk.shown()
        assert "Журнал и база расходятся" in alert
        assert intent.id in alert

    @pytest.mark.parametrize(
        "damage",
        [
            "UPDATE telegram_alerts SET payload_json = '{' WHERE id = 1",
            "UPDATE telegram_alerts SET payload_json = '[]' WHERE id = 1",
            "UPDATE telegram_alerts SET payload_json = '{}' WHERE id = 1",
            'UPDATE telegram_alerts SET payload_json = \'{"message": 1,"details":2}\' WHERE id = 1',
            "UPDATE telegram_alerts SET kind = 'bypass' WHERE id = 1",
            "UPDATE telegram_alerts SET created_at = 'zzz' WHERE id = 1",
        ],
    )
    async def test_damaged_alert_does_not_stop_delivery(self, desk: Desk, damage: str) -> None:
        notifier = desk.notifier()
        await notifier.notify_alert("Первая", {})
        await notifier.notify_alert("Вторая", {})
        await desk.add(transfer())
        async with desk.engine.begin() as connection:
            await connection.exec_driver_sql(damage)
        for _ in range(2):
            await notifier.sync()

        alert, card = desk.shown()
        assert "Вторая" in alert
        assert "Перевод" in card
        assert await notifier.delivery_counts() == {"waiting": 0, "delivered": 2, "failed": 1}

    async def test_only_the_bypass_summary_is_silent(self, desk: Desk) -> None:
        notifier = desk.notifier(dashboard="https://firewall.example.com")
        await notifier.notify_alert("Откат не удался", {"error": "x", "intent_id": "int_000001"})
        await notifier.notify_bypass({"bank": 2})
        await notifier.sync()

        alert, summary = desk.session.messages(ADMIN)
        assert (alert.silent, summary.silent) == (False, True)
        assert alert.buttons == {"В дашборде": "https://firewall.example.com/intents/int_000001"}
        assert summary.buttons == {"Показать попытки": "bypass:show"}

    async def test_locked_database_keeps_the_alert_for_the_next_pass(self, desk: Desk) -> None:
        class Locked(SqlTelegramMessages):
            failures = 1

            async def add_alerts(self, *args: Any) -> None:
                if self.failures:
                    self.failures -= 1
                    raise OperationalError("INSERT", {}, Exception("database is locked"))
                await super().add_alerts(*args)

        notifier = desk.notifier(store=Locked(desk.engine))
        await notifier.notify_alert("Откат не удался", {})
        await notifier.sync()

        assert len(desk.shown()) == 1

    async def test_stale_alert_is_dropped_and_counted(self, desk: Desk) -> None:
        notifier = desk.notifier()
        await notifier.notify_alert("Откат не удался", {})
        assert await notifier.delivery_counts() == {"waiting": 1, "delivered": 0, "failed": 0}

        desk.clock.advance(25 * 3600)
        await notifier.sync()

        assert desk.shown() == []
        assert await notifier.delivery_counts() == {"waiting": 0, "delivered": 0, "failed": 1}

    async def test_delivered_alerts_are_not_kept_forever(self, desk: Desk) -> None:
        notifier = desk.notifier()
        await notifier.notify_alert("старая", {})
        await notifier.sync()
        desk.clock.advance(31 * 24 * 3600)
        await notifier.notify_alert("новая", {})

        with closing(sqlite3.connect(desk.path)) as conn:
            rows = conn.execute("SELECT payload_json FROM telegram_alerts").fetchall()
        assert [json.loads(row[0])["message"] for row in rows] == ["новая"]

    async def test_counts_cover_cards(self, desk: Desk) -> None:
        notifier = desk.notifier(ADMIN, SECOND_ADMIN)
        await desk.add(transfer())
        assert (await notifier.delivery_counts())["waiting"] == 2
        await notifier.sync()
        assert await notifier.delivery_counts() == {"waiting": 0, "delivered": 2, "failed": 0}

    async def test_alerts_of_a_removed_administrator_are_not_waiting(self, desk: Desk) -> None:
        await desk.notifier(ADMIN, SECOND_ADMIN).notify_alert("Откат не выполнен", {})
        notifier = desk.notifier(ADMIN)
        assert (await notifier.delivery_counts())["waiting"] == 1
        await notifier.sync()

        assert await notifier.delivery_counts() == {"waiting": 0, "delivered": 1, "failed": 0}
