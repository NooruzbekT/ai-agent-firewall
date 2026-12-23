from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterable, Sequence
from typing import Protocol

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from aff.gateway.application.auth import RecordAuthFailure
from aff.gateway.application.dto import IntentResult
from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.domain.errors import IntentNotFoundError, InvalidStateError, PolicyChangedError
from aff.gateway.infrastructure.notifications.telegram.format import (
    APPROVE,
    parse_callback,
    status_label,
)
from aff.gateway.infrastructure.notifications.telegram.security import (
    SHOW_BYPASS,
    bypass_details,
)
from aff.shared.logging import get_logger

_log = get_logger(__name__)
ADMIN_IDS_ENV = "TELEGRAM_ADMIN_CHAT_IDS"
SHUTDOWN_SECONDS = 5.0
MAX_RETRY_SECONDS = 60.0


def create_bot(token: str, session: BaseSession | None = None) -> Bot:
    return Bot(token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


class Decide(Protocol):
    async def __call__(self, intent_id: str, *, by: str) -> IntentResult: ...


class RecentBypass(Protocol):
    async def __call__(self) -> Sequence[AuditRecord]: ...


class TelegramDecisions:
    """Решения по заявкам и просмотр попыток обхода; только для перечисленных админов."""

    def __init__(
        self,
        *,
        approve: Decide,
        reject: Decide,
        record_auth_failure: RecordAuthFailure,
        recent_bypass: RecentBypass,
        admin_ids: Iterable[int],
    ) -> None:
        self._approve = approve
        self._reject = reject
        self._record_auth_failure = record_auth_failure
        self._recent_bypass = recent_bypass
        self._admins = frozenset(admin_ids)

    def is_admin(self, user_id: int) -> bool:
        return user_id in self._admins

    async def on_callback(self, user_id: int, data: str | None) -> tuple[str, bool]:
        """Текст всплывающего уведомления и показывать ли его как alert."""
        parsed = parse_callback(data)
        if parsed is None:
            return "Неизвестная команда", True
        # id пользователя, а не чата: в группе кнопки мог бы нажать любой.
        if not self.is_admin(user_id):
            await self._record_auth_failure(
                method="TELEGRAM",
                path="callback",
                reason="not_admin",
                subject=f"telegram:{user_id}",
            )
            return "Нет прав на решение", True
        decision, intent_id = parsed
        decide = self._approve if decision == APPROVE else self._reject
        try:
            await decide(intent_id, by=f"telegram:{user_id}")
        except IntentNotFoundError:
            return "Заявка не найдена", True
        except PolicyChangedError:
            return "Политика изменилась: эта заявка теперь запрещена и закрыта", True
        except InvalidStateError as exc:
            status = exc.details.get("status") or exc.details.get("from")
            label = status_label(status) if isinstance(status, str) else "решена"
            return f"Заявка уже не ждёт решения ({label})", True
        return ("Одобрено" if decision == APPROVE else "Отклонено"), False

    async def bypass_details(self, user_id: int) -> str | None:
        """Текст для личного чата админа; None — нет прав."""
        if not self.is_admin(user_id):
            await self._record_auth_failure(
                method="TELEGRAM",
                path="callback:bypass",
                reason="not_admin",
                subject=f"telegram:{user_id}",
            )
            return None
        return bypass_details(await self._recent_bypass())

    def whoami(self, user_id: int) -> str:
        role = (
            "вы администратор: заявки придут сюда"
            if self.is_admin(user_id)
            else f"впишите этот id в {ADMIN_IDS_ENV} и перезапустите шлюз"
        )
        return f"Ваш id: <code>{user_id}</code> — {role}."


def build_dispatcher(decisions: TelegramDecisions) -> Dispatcher:
    router = Router(name="approvals")

    async def on_callback(callback: CallbackQuery) -> None:
        try:
            text, alert = await decisions.on_callback(callback.from_user.id, callback.data)
        except Exception:
            _log.exception("telegram_callback_failed")
            text, alert = "Ошибка шлюза, попробуйте ещё раз", True
        await callback.answer(text, show_alert=alert)

    async def on_show_bypass(callback: CallbackQuery, bot: Bot) -> None:
        user_id = callback.from_user.id
        text, alert = "", False
        try:
            details = await decisions.bypass_details(user_id)
            if details is None:
                text, alert = "Нет прав на просмотр", True
            else:
                # Ответ на нажатие ограничен 200 символами, поэтому список — отдельным
                # сообщением; личный чат админа совпадает с его id (TELEGRAM_ADMIN_CHAT_IDS).
                await bot.send_message(user_id, details, disable_notification=True)
        except TelegramRetryAfter as exc:
            text, alert = (
                f"Telegram ограничил частоту, повторите через {exc.retry_after} сек.",
                True,
            )
        except TelegramForbiddenError:
            text, alert = "Напишите боту /start в личном чате и нажмите снова", True
        except Exception:
            _log.exception("telegram_callback_failed")
            text, alert = "Ошибка шлюза, попробуйте ещё раз", True
        await callback.answer(text or None, show_alert=alert)

    async def on_whoami(message: Message) -> None:
        if message.from_user is not None:
            await message.answer(decisions.whoami(message.from_user.id))

    # До on_callback: тот без фильтра перехватил бы и эту кнопку.
    router.callback_query.register(on_show_bypass, F.data == SHOW_BYPASS)
    router.callback_query.register(on_callback)
    router.message.register(on_whoami, CommandStart())
    router.message.register(on_whoami, Command("id"))
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher


class TelegramBotRunner:
    """Long polling внутри процесса шлюза: публичный URL для webhook не нужен.

    aiogram сам повторяет `getUpdates`, но не `getMe`, который шлёт перед ним, поэтому сбой
    на старте остановил бы polling навсегда; этот цикл перезапускает его с backoff.
    """

    def __init__(self, bot: Bot, dispatcher: Dispatcher, *, retry_seconds: float = 1.0) -> None:
        self._bot = bot
        self._dispatcher = dispatcher
        self._retry_seconds = retry_seconds
        self._task: asyncio.Task[None] | None = None
        self._closing = asyncio.Event()
        dispatcher.startup.register(self._on_startup)

    def start(self) -> None:
        if self._task is None:
            self._closing.clear()
            self._task = asyncio.create_task(self._run(), name="telegram-polling")

    async def _on_startup(self, bot: Bot) -> None:
        me = await bot.me()
        _log.info("telegram_bot_started", username=me.username)

    async def _run(self) -> None:
        delay = self._retry_seconds
        while not self._closing.is_set():
            try:
                await self._dispatcher.start_polling(
                    self._bot,
                    handle_signals=False,
                    close_bot_session=False,
                    tasks_shutdown_timeout=SHUTDOWN_SECONDS,
                )
                return
            except TelegramUnauthorizedError:
                _log.error("telegram_token_rejected")
                return
            except Exception as exc:
                if self._closing.is_set():
                    return
                _log.warning("telegram_polling_failed", error=type(exc).__name__, retry_in=delay)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closing.wait(), delay)
            delay = min(delay * 2, MAX_RETRY_SECONDS)

    async def aclose(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        self._closing.set()
        if not task.done():
            try:
                await asyncio.wait_for(self._dispatcher.stop_polling(), SHUTDOWN_SECONDS * 2)
            except (RuntimeError, TimeoutError):
                # RuntimeError: polling сейчас не идёт (между попытками или ещё стартует).
                task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
