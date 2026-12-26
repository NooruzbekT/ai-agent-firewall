from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from typing import Final, Protocol

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, ReplyParameters
from sqlalchemy.exc import SQLAlchemyError

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import RecordDamagedError
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.infrastructure.db.telegram_messages import (
    AlertStatus,
    CardKey,
    CardState,
    SentCard,
    StoredAlert,
)
from aff.gateway.infrastructure.notifications.telegram.alerts import alert_text, bypass_text
from aff.gateway.infrastructure.notifications.telegram.buttons import (
    alert_keyboard,
    bypass_keyboard,
    card_keyboard,
    confirm_keyboard,
)
from aff.gateway.infrastructure.notifications.telegram.cards import Cards, needs_confirmation
from aff.gateway.infrastructure.notifications.telegram.text import MAX_TEXT, clip, without_markup
from aff.shared.logging import get_logger, log_context

_log = get_logger(__name__)
SYNC_SECONDS: Final = 3.0
MAX_BACKOFF_SECONDS: Final = 60.0
# Пауза чату, который не принимает сообщения (бот заблокирован, /start не нажат), и сообщению,
# которое Telegram отверг; после ошибки 5xx — короткая.
PAUSE_SECONDS: Final = 60.0
SERVER_ERROR_PAUSE_SECONDS: Final = 5.0
ALERT_LIFETIME: Final = timedelta(hours=24)
ALERT: Final = "alert"
BYPASS: Final = "bypass"
NO_PREVIEW: Final = LinkPreviewOptions(is_disabled=True)
# Описания ошибок Bot API: отдельных кодов у них нет.
NOT_MODIFIED: Final = "message is not modified"
_GONE: Final = ("message to edit not found", "message can't be edited", "message_id_invalid")
_NO_CHAT: Final = ("chat not found", "user is deactivated", "peer_id_invalid")
# Сбой касается всех отправок: продолжать проход нет смысла. `429` сюда не входит: предел
# Telegram назначает чату, а общий для бота соблюдает `SendPace`.
_OUTAGE = (
    TelegramNetworkError,
    TelegramUnauthorizedError,
    SQLAlchemyError,
)


class DeliveryStore(Protocol):
    async def due_cards(self, chats: Collection[int], now: datetime) -> list[CardKey]: ...
    async def state(self, intent_id: str) -> CardState | None: ...
    async def sent(self, key: CardKey) -> SentCard | None: ...
    async def save(self, key: CardKey, card: SentCard) -> None: ...
    async def forget(self, key: CardKey) -> None: ...
    async def due_reminders(self, chats: Collection[int], now: datetime) -> list[CardKey]: ...
    async def add_alerts(
        self, chats: Collection[int], kind: str, payload: Mapping[str, object], at: datetime
    ) -> None: ...
    async def waiting_alerts(self, chats: Collection[int]) -> list[StoredAlert]: ...
    async def finish_alert(self, alert_id: int, status: AlertStatus) -> None: ...
    async def counts(self, chats: Collection[int], now: datetime) -> dict[str, int]: ...


class TelegramNotifier:
    """Доставка выравниванием: проход сравнивает заявки с карточками в БД, досылает недостающие и
    перерисовывает отставшие. Вызовы о заявках только будят его, тревоги ложатся в очередь в БД:
    сбой сети и перезапуск их не теряют. Тревога старше `ALERT_LIFETIME` не отправляется.

    Текст и кнопки карточки меняются только одной правкой: версия предпросмотра в кнопках
    всегда от того текста, который виден.

    Ключа идемпотентности у Bot API нет: если Telegram принял карточку, а ответ не дошёл,
    придёт вторая. Номер первой неизвестен, поэтому её убирает только нажатие на ней самой
    (`drop_copy`).
    """

    def __init__(
        self,
        bot: Bot,
        chat_ids: Iterable[int],
        store: DeliveryStore,
        cards: Cards,
        clock: Clock,
        *,
        dashboard: str | None = None,
        remind_before: timedelta = timedelta(0),
        sync_seconds: float = SYNC_SECONDS,
    ) -> None:
        self._bot = bot
        self._chats = frozenset(chat_ids)
        self._store = store
        self._cards = cards
        self._clock = clock
        self._dashboard = dashboard
        self._remind_before = remind_before
        self._sync_seconds = sync_seconds
        self._wake = asyncio.Event()
        self._closing = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        # Карточку меняют и проход, и нажатия: клавиатура не должна вернуться на решённую.
        self._lock = asyncio.Lock()
        self._paused: dict[object, float] = {}
        self._unsaved: list[Callable[[], Awaitable[None]]] = []

    async def notify_pending(self, intent: Intent) -> None:
        self._wake.set()

    async def notify_decided(self, intent: Intent) -> None:
        self._wake.set()

    async def notify_alert(self, message: str, details: Mapping[str, object]) -> None:
        await self._enqueue(ALERT, {"message": message, "details": dict(details)})

    async def notify_bypass(self, counts: Mapping[str, int]) -> None:
        await self._enqueue(BYPASS, {"counts": dict(counts)})

    async def delivery_counts(self) -> Mapping[str, int]:
        return await self._store.counts(self._chats, self._clock.now())

    def start(self) -> None:
        if not self._chats:
            _log.warning("telegram_no_admin_chats")
        if self._worker is None:
            self._closing.clear()
            self._worker = asyncio.create_task(self._run(), name="telegram-notifier")

    async def aclose(self, grace_seconds: float = 5.0) -> None:
        """Отправку в полёте дожидаемся: прерванная оставила бы карточку без записи в БД."""
        worker, self._worker = self._worker, None
        if worker is None:
            return
        self._closing.set()
        self._wake.set()
        with contextlib.suppress(TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(worker, grace_seconds)

    def resume(self, chat_id: int) -> None:
        """Чат снова открыт: человек написал боту."""
        self._paused.pop(chat_id, None)
        self._wake.set()

    async def sync(self) -> None:
        """Один проход. Общий сбой Telegram прерывает его исключением, остальное догонит
        следующий."""
        await self._save_unsaved()
        for alert in await self._store.waiting_alerts(self._open_chats()):
            await self._guarded(alert.chat_id, alert.id, partial(self._send_alert, alert))
        for key in await self._store.due_cards(self._open_chats(), self._clock.now()):
            await self._guarded(key.chat_id, key, partial(self._align, key))
        for key in await self._store.due_reminders(self._open_chats(), self._clock.now()):
            await self._guarded(key.chat_id, key, partial(self._remind, key))

    async def confirm_first(self, key: CardKey, message_id: int, version: str) -> bool:
        """True — заявке нужно второе нажатие, и клавиатура для него показана."""
        async with self._lock:
            state = await self._store.state(key.intent_id)
            if state is None or not _is_pending(state):
                return False
            intent = state.intent
            if intent.preview.version != version or not needs_confirmation(intent):
                return False
            title = self._cards.headline(intent)
            markup = confirm_keyboard(intent, title, self._dashboard, self._clock.now())
            await self._draw_pending(key, message_id, state, markup)
        return True

    async def reset_keyboard(self, key: CardKey, message_id: int) -> bool:
        """Карточка заново, с первыми кнопками; False — заявка уже не ждёт решения."""
        async with self._lock:
            state = await self._store.state(key.intent_id)
            if state is None or not _is_pending(state):
                return False
            await self._draw_pending(key, message_id, state, self._keyboard(state))
        return True

    async def bring_down(self, key: CardKey) -> bool:
        """Новая карточка внизу чата вместо прежней; False — заявка уже не ждёт решения."""
        async with self._lock:
            state, card = await self._store.state(key.intent_id), await self._store.sent(key)
            if state is None or not _is_pending(state):
                return False
            await self._send_card(key, state, card)
            if card is not None:
                await self._delete(key.chat_id, card.message_id)
        return True

    async def drop_copy(self, key: CardKey, message_id: int) -> None:
        card = await self._store.sent(key)
        if card is not None and card.message_id != message_id:
            await self._delete(key.chat_id, message_id)

    async def _enqueue(self, kind: str, payload: Mapping[str, object]) -> None:
        """База занята — тревога ждёт в памяти и запишется в начале следующего прохода."""
        add = partial(self._store.add_alerts, self._chats, kind, payload, self._clock.now())
        with contextlib.suppress(SQLAlchemyError):
            await self._save(add)
        self._wake.set()

    async def _run(self) -> None:
        failures = 0
        while not self._closing.is_set():
            self._wake.clear()
            try:
                await self.sync()
            except Exception as exc:
                delay = min(2.0**failures, MAX_BACKOFF_SECONDS)
                failures += 1
                _log.warning("telegram_sync_failed", error=type(exc).__name__, retry_in=delay)
                await self._rest(delay)
            else:
                failures = 0
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self._next_pass())

    async def _rest(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._closing.wait(), seconds)

    def _next_pass(self) -> float:
        """Через сколько секунд новый проход: сразу, если истекла хоть одна пауза."""
        now = time.monotonic()
        waiting = {target: until for target, until in self._paused.items() if until > now}
        expired = len(waiting) < len(self._paused)
        self._paused = waiting
        return 0.0 if expired else min([self._sync_seconds, *(u - now for u in waiting.values())])

    def _open_chats(self) -> frozenset[int]:
        return frozenset(chat for chat in self._chats if self._is_open(chat))

    def _is_open(self, chat_id: int) -> bool:
        return not (self._is_paused(chat_id) or self._is_paused(_rate_limit(chat_id)))

    def _is_paused(self, target: object) -> bool:
        return self._paused.get(target, 0.0) > time.monotonic()

    async def _guarded(
        self, chat_id: int, item: object, deliver: Callable[[], Awaitable[None]]
    ) -> None:
        """Сбой одного чата или одного сообщения не задерживает остальные."""
        if not self._is_open(chat_id) or self._is_paused(item):
            return
        try:
            await deliver()
        except _OUTAGE:
            raise
        except TelegramRetryAfter as exc:
            _log.warning("telegram_rate_limited", chat_id=chat_id, retry_after=exc.retry_after)
            self._pause(_rate_limit(chat_id), exc.retry_after)
        except (TelegramServerError, ClientDecodeError) as exc:
            # ClientDecodeError — вместо JSON пришла страница прокси, например с 502.
            _log.warning("telegram_server_error", chat_id=chat_id, error=exc.message)
            self._pause(item, SERVER_ERROR_PAUSE_SECONDS)
        except Exception as exc:
            if _is_unreachable(exc):
                _log.warning("telegram_chat_unreachable", chat_id=chat_id, error=str(exc))
                self._pause(chat_id, PAUSE_SECONDS)
            else:
                _log.exception("telegram_delivery_failed", chat_id=chat_id, item=str(item))
                self._pause(item, PAUSE_SECONDS)

    def _pause(self, target: object, seconds: float) -> None:
        self._paused[target] = time.monotonic() + seconds

    async def _align(self, key: CardKey) -> None:
        with log_context(intent_id=key.intent_id):
            async with self._lock:
                state, card = await self._store.state(key.intent_id), await self._store.sent(key)
                if state is None:
                    return
                if card is None:
                    if _is_pending(state):
                        await self._send_card(key, state, None)
                elif card.shown != state.revision:
                    await self._redraw(key, state, card)

    async def _send_card(self, key: CardKey, state: CardState, previous: SentCard | None) -> None:
        now = self._clock.now()
        text = self._cards.pending(state.intent, now)
        message_id = await self._send(key.chat_id, text, markup=self._keyboard(state))
        if previous is None:
            card = SentCard(message_id, state.revision, self._remind_at(state.intent, now))
        else:
            card = replace(previous, message_id=message_id, shown=state.revision)
        await self._save(lambda: self._store.save(key, card))

    async def _redraw(self, key: CardKey, state: CardState, card: SentCard) -> None:
        if _is_pending(state):
            await self._draw_pending(key, card.message_id, state, self._keyboard(state))
            return
        text = self._cards.closed(state.intent, state.operation, key.chat_id)
        await self._edit(key.chat_id, card.message_id, text, None)
        if card.reminder_id is not None:
            await self._delete(key.chat_id, card.reminder_id)
            card = replace(card, reminder_id=None)
        await self._save(lambda: self._store.save(key, replace(card, shown=state.revision)))

    async def _draw_pending(
        self, key: CardKey, message_id: int, state: CardState, markup: InlineKeyboardMarkup
    ) -> None:
        text = self._cards.pending(state.intent, self._clock.now())
        shown = await self._edit(key.chat_id, message_id, text, markup)
        card = await self._store.sent(key)
        if card is None or card.message_id != message_id:
            return
        if not shown:
            # Карточку удалили из чата: следующий проход пришлёт её заново.
            await self._store.forget(key)
        elif card.shown != state.revision:
            drawn = replace(card, shown=state.revision)
            await self._save(lambda: self._store.save(key, drawn))

    async def _remind(self, key: CardKey) -> None:
        async with self._lock:
            state, card = await self._store.state(key.intent_id), await self._store.sent(key)
            if state is None or card is None or not _is_pending(state):
                return
            text = self._cards.reminder(state.intent, self._clock.now())
            reminder_id = await self._send(key.chat_id, text, reply_to=card.message_id)
            marked = replace(card, remind_at=None, reminder_id=reminder_id)
            await self._save(lambda: self._store.save(key, marked))

    def _remind_at(self, intent: Intent, now: datetime) -> datetime | None:
        """Карточке, пришедшей позже этого момента, напоминание не нужно."""
        if intent.expires_at is None or not self._remind_before:
            return None
        at = intent.expires_at - self._remind_before
        return at if at > now else None

    async def _send_alert(self, alert: StoredAlert) -> None:
        if self._clock.now() - alert.created_at > ALERT_LIFETIME:
            _log.error("telegram_alert_expired", chat_id=alert.chat_id, kind=alert.kind)
            await self._store.finish_alert(alert.id, AlertStatus.FAILED)
            return
        try:
            text, markup = await self._alert_message(alert)
        except SQLAlchemyError:
            raise
        except Exception:
            _log.exception("telegram_alert_unreadable", id=alert.id)
            await self._store.finish_alert(alert.id, AlertStatus.FAILED)
            return
        # Сводка обхода без звука — см. ApprovalNotifier.notify_bypass.
        await self._send(alert.chat_id, text, markup=markup, silent=alert.kind == BYPASS)
        await self._save(lambda: self._store.finish_alert(alert.id, AlertStatus.DELIVERED))

    async def _alert_message(self, alert: StoredAlert) -> tuple[str, InlineKeyboardMarkup | None]:
        if alert.kind == BYPASS:
            return bypass_text(alert.payload["counts"]), bypass_keyboard()
        message, details = alert.payload["message"], alert.payload["details"]
        intent_id = details.get("intent_id")
        subject = await self._subject(str(intent_id)) if intent_id else ""
        text = alert_text(message, details, alert.created_at, self._cards.times, subject)
        return text, alert_keyboard(intent_id, self._dashboard)

    async def _subject(self, intent_id: str) -> str:
        try:
            state = await self._store.state(intent_id)
        except RecordDamagedError:
            # Об испорченной строке сама тревога и говорит.
            return ""
        return self._cards.subject(state.intent) if state else ""

    async def _save(self, write: Callable[[], Awaitable[None]]) -> None:
        """Незаписанное повторяется до отправок: без отметки ушло бы второе такое сообщение."""
        try:
            await write()
        except Exception:
            self._unsaved.append(write)
            raise

    async def _save_unsaved(self) -> None:
        while self._unsaved:
            await self._unsaved[0]()
            self._unsaved.pop(0)

    def _keyboard(self, state: CardState) -> InlineKeyboardMarkup:
        title = self._cards.headline(state.intent)
        return card_keyboard(state.intent, title, self._dashboard)

    async def _send(
        self,
        chat_id: int,
        text: str,
        *,
        markup: InlineKeyboardMarkup | None = None,
        silent: bool = False,
        reply_to: int | None = None,
    ) -> int:
        reply = (
            ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to is not None
            else None
        )

        async def send(body: str, parse_mode: str | Default | None) -> int:
            message = await self._bot.send_message(
                chat_id,
                body,
                parse_mode=parse_mode,
                reply_markup=markup,
                reply_parameters=reply,
                link_preview_options=NO_PREVIEW,
                # None, а не False: поле не попадает в запрос.
                disable_notification=silent or None,
            )
            return message.message_id

        return await _or_plain(send, text)

    async def _edit(
        self, chat_id: int, message_id: int, text: str, markup: InlineKeyboardMarkup | None
    ) -> bool:
        """False — сообщения больше нет."""

        async def edit(body: str, parse_mode: str | Default | None) -> bool:
            try:
                await self._bot.edit_message_text(
                    text=body,
                    chat_id=chat_id,
                    message_id=message_id,
                    parse_mode=parse_mode,
                    reply_markup=markup,
                    link_preview_options=NO_PREVIEW,
                )
            except TelegramBadRequest as exc:
                if NOT_MODIFIED in exc.message:
                    return True
                if _mentions(exc, _GONE):
                    return False
                raise
            return True

        return await _or_plain(edit, text)

    async def _delete(self, chat_id: int, message_id: int) -> None:
        # Старше 48 часов или уже удалено — остаётся как есть.
        with contextlib.suppress(TelegramBadRequest):
            await self._bot.delete_message(chat_id, message_id)


async def _or_plain[T](call: Callable[[str, str | Default | None], Awaitable[T]], text: str) -> T:
    """Если Telegram не принял разметку, тот же текст уходит без неё."""
    try:
        return await call(text, Default("parse_mode"))
    except TelegramBadRequest as exc:
        if _is_unreachable(exc):
            raise
        _log.warning("telegram_text_rejected", error=exc.message)
        return await call(clip(without_markup(text), MAX_TEXT), None)


def _rate_limit(chat_id: int) -> tuple[str, int]:
    """Ключ паузы отдельно от закрытого чата: `/start` её не снимает."""
    return "429", chat_id


def _is_pending(state: CardState) -> bool:
    return state.intent.status is IntentStatus.PENDING_APPROVAL


def _is_unreachable(exc: Exception) -> bool:
    if isinstance(exc, TelegramForbiddenError):
        return True
    return isinstance(exc, TelegramBadRequest) and _mentions(exc, _NO_CHAT)


def _mentions(exc: TelegramBadRequest, phrases: tuple[str, ...]) -> bool:
    text = exc.message.lower()
    return any(phrase in text for phrase in phrases)
