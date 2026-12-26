from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import (
    AiogramError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.filters import Command, CommandStart
from aiogram.methods import EditMessageText, Response, SendMessage, TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.exc import SQLAlchemyError

from aff.gateway.application.admin.summary import Summary
from aff.gateway.application.auth import RecordAuthFailure
from aff.gateway.application.dto import IntentResult
from aff.gateway.application.rate_limit import (
    ANONYMOUS,
    ANONYMOUS_BURST,
    ANONYMOUS_RATE,
    Limit,
    TokenBuckets,
)
from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import (
    ConnectorUnavailableError,
    IntentNotFoundError,
    InvalidStateError,
    PolicyChangedError,
    PreviewChangedError,
    RecordDamagedError,
    UpstreamError,
)
from aff.gateway.domain.ports.repositories import IntentFilter
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.infrastructure.db.telegram_messages import CardKey
from aff.gateway.infrastructure.notifications.telegram.alerts import bypass_details
from aff.gateway.infrastructure.notifications.telegram.buttons import (
    APPROVE,
    BACK,
    CONFIRM,
    PAGE,
    REJECT,
    SHOW_BYPASS,
    SHOW_CARD,
    Press,
    parse_page,
    parse_press,
)
from aff.gateway.infrastructure.notifications.telegram.cards import Cards
from aff.gateway.infrastructure.notifications.telegram.menu import (
    COMMANDS,
    DESCRIPTION,
    HELP,
    HINT,
    SHORT_DESCRIPTION,
    pending_list,
    start_text,
    status_text,
)
from aff.gateway.infrastructure.notifications.telegram.notifier import NO_PREVIEW, NOT_MODIFIED
from aff.gateway.infrastructure.notifications.telegram.text import bold
from aff.gateway.infrastructure.notifications.telegram.wording import STATUS, failure_text
from aff.shared.ids import IdPrefix, new_id
from aff.shared.logging import get_logger, log_context

_log = get_logger(__name__)
SHUTDOWN_SECONDS: Final = 5.0
MAX_RETRY_SECONDS: Final = 60.0
BATCH: Final = 200
# Как у вызовов с неверным ключом, но отдельно от них.
STRANGERS: Final = Limit(ANONYMOUS_RATE, ANONYMOUS_BURST)
# Bot API пропускает около 30 сообщений в секунду на бота.
MESSAGES_PER_SECOND: Final = 25


class SendPace(BaseRequestMiddleware):
    """Общий предел на бота: карточки, тревоги и ответы на команды идут через одну очередь."""

    def __init__(self) -> None:
        self._next = 0.0

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        if isinstance(method, SendMessage | EditMessageText):
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + 1 / MESSAGES_PER_SECOND
            await asyncio.sleep(at - now)
        return await make_request(bot, method)


def create_bot(token: str, session: BaseSession | None = None) -> Bot:
    bot = Bot(token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(SendPace())
    return bot


class Approve(Protocol):
    async def __call__(
        self, intent_id: str, *, by: str, request_id: str | None, preview_version: str | None
    ) -> IntentResult: ...


class Reject(Protocol):
    async def __call__(
        self, intent_id: str, *, by: str, request_id: str | None
    ) -> IntentResult: ...


class CardDesk(Protocol):
    """Реализует `TelegramNotifier`: карточки меняет и фоновая доставка."""

    async def confirm_first(self, key: CardKey, message_id: int, version: str) -> bool: ...
    async def reset_keyboard(self, key: CardKey, message_id: int) -> bool: ...
    async def bring_down(self, key: CardKey) -> bool: ...
    async def drop_copy(self, key: CardKey, message_id: int) -> None: ...
    def resume(self, chat_id: int) -> None: ...


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    markup: InlineKeyboardMarkup | None = None


@dataclass(frozen=True, slots=True)
class Toast:
    """Ответ на нажатие; `alert` — окно, которое нужно закрыть."""

    text: str = ""
    alert: bool = False


NO_RIGHTS: Final = Toast("Нет прав на решение", alert=True)
NO_VIEW: Final = Toast("Нет прав на просмотр", alert=True)
NOT_WAITING: Final = Toast("Заявка уже не ждёт решения", alert=True)
DAMAGED: Final = Toast(
    "Запись в базе повреждена, решать по ней нельзя. Проверьте журнал в дашборде", alert=True
)
GATEWAY_ERROR: Final = Toast("Ошибка шлюза, попробуйте ещё раз", alert=True)


class TelegramDesk:
    """Что бот отвечает на нажатия и команды. Решать и смотреть могут только администраторы:
    проверяется номер человека, а не чата."""

    def __init__(
        self,
        *,
        approve: Approve,
        reject: Reject,
        cards: Cards,
        desk: CardDesk,
        uow: UnitOfWorkFactory,
        clock: Clock,
        summary: Callable[[], Awaitable[Summary]],
        recent_bypass: Callable[[], Awaitable[Sequence[AuditRecord]]],
        record_auth_failure: RecordAuthFailure,
        admin_ids: Iterable[int],
    ) -> None:
        self._approve = approve
        self._reject = reject
        self._cards = cards
        self._desk = desk
        self._uow = uow
        self._clock = clock
        self._summary = summary
        self._recent_bypass = recent_bypass
        self._record_auth_failure = record_auth_failure
        self._admins = frozenset(admin_ids)
        self._strangers = TokenBuckets(time.monotonic)

    async def press(self, user_id: int, message_id: int, data: str | None) -> Toast:
        if not await self._allowed(user_id, "callback"):
            return NO_RIGHTS
        press = parse_press(data)
        if press is None:
            return Toast("Кнопка устарела. Откройте заявку через /pending", alert=True)
        key = CardKey(press.intent_id, user_id)
        with log_context(intent_id=press.intent_id):
            if press.kind == SHOW_CARD:
                shown = await self._desk.bring_down(key)
                return Toast() if shown else NOT_WAITING
            if press.kind == BACK:
                if await self._desk.reset_keyboard(key, message_id):
                    return Toast()
                await self._drop_copy(key, message_id)
                return NOT_WAITING
            if press.kind == APPROVE and await self._desk.confirm_first(
                key, message_id, press.version
            ):
                return Toast("Сверьте данные в карточке и подтвердите")
            if press.kind == CONFIRM and press.too_fast(self._clock.now()):
                return Toast("Слишком быстро. Прочитайте карточку и нажмите ещё раз")
            toast = await self._decide(press, user_id)
            await self._drop_copy(key, message_id)
            return toast

    async def _drop_copy(self, key: CardKey, message_id: int) -> None:
        """Сбой здесь не меняет ответа: решение уже записано."""
        try:
            await self._desk.drop_copy(key, message_id)
        except (AiogramError, SQLAlchemyError) as exc:
            _log.warning("telegram_copy_not_removed", error=type(exc).__name__)

    async def _decide(self, press: Press, user_id: int) -> Toast:
        by, request_id = f"telegram:{user_id}", new_id(IdPrefix.REQUEST)
        try:
            if press.kind == REJECT:
                await self._reject(press.intent_id, by=by, request_id=request_id)
                return Toast("Отклонено")
            await self._approve(
                press.intent_id, by=by, request_id=request_id, preview_version=press.version
            )
        except IntentNotFoundError:
            return Toast("Заявка не найдена", alert=True)
        except PolicyChangedError:
            return Toast("Правила изменились: действие теперь запрещено, заявка закрыта", True)
        except PreviewChangedError as exc:
            if exc.details.get("would_succeed") is False:
                error = exc.details.get("error")
                reason = failure_text(error) if error else "причина неизвестна"
                return Toast(f"Сейчас операция не пройдёт: {reason}. Заявка ещё ждёт", alert=True)
            return Toast("Данные изменились, карточка сейчас обновится. Решите заново", True)
        except (ConnectorUnavailableError, UpstreamError):
            return Toast("Система не отвечает, проверить операцию нельзя. Попробуйте позже", True)
        except InvalidStateError as exc:
            status = exc.details.get("status") or exc.details.get("from")
            label = next((text for key, text in STATUS.items() if key == status), "решена")
            return Toast(f"Заявка уже не ждёт решения ({label})", alert=True)
        return Toast("Одобрено")

    async def bypass(self, user_id: int) -> Reply | None:
        """None — нет прав."""
        if not await self._allowed(user_id, "callback:bypass"):
            return None
        return Reply(bypass_details(await self._recent_bypass(), self._cards.times))

    async def pending(self, user_id: int) -> Reply | None:
        if user_id not in self._admins:
            return await self._refuse(user_id, "command:pending")
        return await self._waiting(0)

    async def page(self, user_id: int, number: int) -> Reply | None:
        """None — нет прав."""
        if not await self._allowed(user_id, "callback:page"):
            return None
        return await self._waiting(number)

    async def _waiting(self, page: int) -> Reply:
        flt, now = IntentFilter(statuses=(IntentStatus.PENDING_APPROVAL,)), self._clock.now()
        found: list[Intent] = []
        damaged = 0
        cursor: str | None = None
        async with self._uow(read_only=True) as uow:
            while True:
                batch = await uow.intents.list(flt, cursor=cursor, limit=BATCH)
                found += batch.items
                damaged += len(batch.damaged)
                if (cursor := batch.next_cursor) is None:
                    break
        waiting = [i for i in found if i.expires_at is not None and i.expires_at > now]
        waiting.sort(key=lambda intent: intent.expires_at or now)
        return Reply(*pending_list(waiting, self._cards, now, page, damaged))

    async def status(self, user_id: int) -> Reply | None:
        if user_id not in self._admins:
            return await self._refuse(user_id, "command:status")
        return Reply(status_text(await self._summary()))

    def help(self, user_id: int) -> Reply | None:
        return Reply(HELP) if user_id in self._admins else self.start(user_id)

    def hint(self, user_id: int) -> Reply | None:
        return Reply(HINT) if user_id in self._admins else None

    def start(self, user_id: int) -> Reply | None:
        if user_id not in self._admins:
            return self._introduce(user_id) if self._admits_stranger() else None
        self._desk.resume(user_id)
        return Reply(start_text(user_id, admin=True))

    def _introduce(self, user_id: int) -> Reply:
        return Reply(start_text(user_id, admin=False))

    def _admits_stranger(self) -> bool:
        """Сверх предела посторонний не получает ни ответа, ни записи: ответы заняли бы общий
        предел отправок, а записи журнала не удалить."""
        return not self._strangers.take(ANONYMOUS, STRANGERS)

    async def _refuse(self, user_id: int, path: str) -> Reply | None:
        if not self._admits_stranger():
            return None
        await self._record_auth_failure(
            method="TELEGRAM", path=path, reason="not_admin", subject=f"telegram:{user_id}"
        )
        return self._introduce(user_id)

    async def _allowed(self, user_id: int, path: str) -> bool:
        if user_id in self._admins:
            return True
        await self._refuse(user_id, path)
        return False


def build_dispatcher(desk: TelegramDesk) -> Dispatcher:
    router = Router(name="approvals")
    # Ответы с суммами и клиентами — только в личный чат.
    router.message.filter(F.chat.type == ChatType.PRIVATE)

    def button(
        handle: Callable[[int, int, str, Bot], Awaitable[Toast]],
    ) -> Callable[[CallbackQuery, Bot], Awaitable[None]]:
        async def on_callback(callback: CallbackQuery, bot: Bot) -> None:
            # Без сообщения нажатие приходит только из inline-режима, которым бот не пользуется.
            if callback.message is None:
                return
            user_id, message_id = callback.from_user.id, callback.message.message_id
            try:
                toast = await handle(user_id, message_id, callback.data or "", bot)
            except RecordDamagedError:
                toast = DAMAGED
            except TelegramRetryAfter as exc:
                text = f"Telegram ограничил частоту, повторите через {exc.retry_after} с"
                toast = Toast(text, alert=True)
            except TelegramForbiddenError:
                toast = Toast("Напишите боту /start в личном чате и нажмите снова", alert=True)
            except Exception:
                _log.exception("telegram_callback_failed")
                toast = GATEWAY_ERROR
            await _answer(callback, toast)

        return on_callback

    async def press(user_id: int, message_id: int, data: str, _bot: Bot) -> Toast:
        return await desk.press(user_id, message_id, data)

    async def show_bypass(user_id: int, _message_id: int, _data: str, bot: Bot) -> Toast:
        reply = await desk.bypass(user_id)
        if reply is None:
            return NO_VIEW
        # Ответ на нажатие ограничен 200 символами; id личного чата равен id человека.
        await bot.send_message(user_id, reply.text, disable_notification=True)
        return Toast()

    async def turn_page(user_id: int, message_id: int, data: str, bot: Bot) -> Toast:
        reply = await desk.page(user_id, parse_page(data))
        if reply is None:
            return NO_VIEW
        try:
            await bot.edit_message_text(
                text=reply.text,
                chat_id=user_id,
                message_id=message_id,
                reply_markup=reply.markup,
                link_preview_options=NO_PREVIEW,
            )
        except TelegramBadRequest as exc:
            if NOT_MODIFIED not in exc.message:
                raise
        return Toast()

    def command(
        handle: Callable[[int], Awaitable[Reply | None]],
    ) -> Callable[[Message], Awaitable[None]]:
        async def on_message(message: Message) -> None:
            if message.from_user is None:
                return
            try:
                reply = await handle(message.from_user.id)
            except Exception:
                _log.exception("telegram_command_failed")
                reply = Reply(f"❗ {bold('Шлюз не смог ответить')}\nПопробуйте ещё раз.")
            if reply is not None:
                await message.answer(
                    reply.text, reply_markup=reply.markup, link_preview_options=NO_PREVIEW
                )

        return on_message

    async def start(user_id: int) -> Reply | None:
        return desk.start(user_id)

    async def show_help(user_id: int) -> Reply | None:
        return desk.help(user_id)

    async def show_hint(user_id: int) -> Reply | None:
        return desk.hint(user_id)

    # Обработчики без своего фильтра — последними: они перехватили бы и остальное.
    router.callback_query.register(button(show_bypass), F.data == SHOW_BYPASS)
    router.callback_query.register(button(turn_page), F.data.startswith(f"{PAGE}:"))
    router.callback_query.register(button(press))
    router.message.register(command(start), CommandStart(ignore_case=True))
    router.message.register(command(start), Command("id", ignore_case=True))
    router.message.register(command(desk.pending), Command("pending", ignore_case=True))
    router.message.register(command(desk.status), Command("status", ignore_case=True))
    router.message.register(command(show_help), Command("help", ignore_case=True))
    router.message.register(command(show_hint), F.text)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher


async def _answer(callback: CallbackQuery, toast: Toast) -> None:
    try:
        await callback.answer(toast.text or None, show_alert=toast.alert)
    except TelegramBadRequest as exc:
        # Нажатие, полученное после простоя, Telegram уже закрыл; решение всё равно принято.
        _log.warning("telegram_answer_rejected", error=exc.message)


async def publish_profile(bot: Bot) -> None:
    """Меню и описание. Меняются только при отличии: на эти методы у Telegram жёсткий лимит."""
    try:
        # Полученные объекты привязаны к боту и поэтому никогда не равны своим.
        published = [(c.command, c.description) for c in await bot.get_my_commands()]
        if published != [(c.command, c.description) for c in COMMANDS]:
            await bot.set_my_commands(COMMANDS)
        if (await bot.get_my_description()).description != DESCRIPTION:
            await bot.set_my_description(DESCRIPTION)
        if (await bot.get_my_short_description()).short_description != SHORT_DESCRIPTION:
            await bot.set_my_short_description(SHORT_DESCRIPTION)
    except TelegramAPIError as exc:
        _log.warning("telegram_profile_not_updated", error=exc.message)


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
        await publish_profile(bot)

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
