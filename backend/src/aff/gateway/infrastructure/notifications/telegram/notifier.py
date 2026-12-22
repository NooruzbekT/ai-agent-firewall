from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup, Message

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.infrastructure.notifications.telegram.format import (
    alert_text,
    decided_fallback,
    decided_text,
    keyboard,
    pending_fallback,
    pending_text,
)
from aff.gateway.infrastructure.notifications.telegram.security import (
    bypass_keyboard,
    bypass_text,
)
from aff.shared.logging import get_logger

_log = get_logger(__name__)
QUEUE_SIZE = 1000
RATE_LIMIT_RETRIES = 3
MAX_RETRY_AFTER = 60.0
# Описание ошибки Bot API, когда правка не меняет сообщение.
_NOT_MODIFIED = "message is not modified"


class MessageStore(Protocol):
    async def add(self, intent_id: str, chat_id: int, message_id: int) -> None: ...

    async def for_intent(self, intent_id: str) -> list[tuple[int, int]]: ...


@dataclass(frozen=True, slots=True)
class _Job:
    kind: Literal["pending", "decided", "alert", "bypass"]
    intent: Intent | None = None
    message: str = ""
    details: Mapping[str, object] | None = None
    counts: Mapping[str, int] | None = None


class TelegramNotifier:
    """Вызовы только ставят в очередь: медленный или недоступный Telegram не должен
    задерживать запрос агента. Один воркер сохраняет порядок, поэтому `decided` никогда
    не обгонит свой `pending`.
    """

    def __init__(
        self,
        bot: Bot,
        chat_ids: Iterable[int],
        store: MessageStore,
        *,
        queue_size: int = QUEUE_SIZE,
    ) -> None:
        self._bot = bot
        self._chats = tuple(sorted(set(chat_ids)))
        self._store = store
        self._queue: asyncio.Queue[_Job] = asyncio.Queue(maxsize=queue_size)
        self._worker: asyncio.Task[None] | None = None

    async def notify_pending(self, intent: Intent) -> None:
        self._put(_Job("pending", intent=intent))

    async def notify_decided(self, intent: Intent) -> None:
        self._put(_Job("decided", intent=intent))

    async def notify_alert(self, message: str, details: Mapping[str, object]) -> None:
        self._put(_Job("alert", message=message, details=dict(details)))

    async def notify_bypass(self, counts: Mapping[str, int]) -> None:
        self._put(_Job("bypass", counts=dict(counts)))

    def start(self) -> None:
        if not self._chats:
            _log.warning("telegram_no_admin_chats")
        if self._worker is None:
            self._worker = asyncio.create_task(self._run(), name="telegram-notifier")

    async def flush(self) -> None:
        await self._queue.join()

    async def aclose(self, grace_seconds: float = 5.0) -> None:
        if self._worker is None:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._queue.join(), grace_seconds)
        self._worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._worker
        self._worker = None

    def _put(self, job: _Job) -> None:
        try:
            self._queue.put_nowait(job)
        except asyncio.QueueFull:
            _log.error("telegram_queue_full", kind=job.kind)

    async def _run(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                await self._handle(job)
            except Exception:
                _log.exception("telegram_job_failed", kind=job.kind)
            finally:
                self._queue.task_done()

    async def _handle(self, job: _Job) -> None:
        if job.kind == "pending" and job.intent is not None:
            await self._send_pending(job.intent)
        elif job.kind == "decided" and job.intent is not None:
            await self._edit_decided(job.intent)
        elif job.kind == "alert":
            await self._send_alert(job.message, dict(job.details or {}))
        elif job.kind == "bypass":
            await self._send_bypass(job.counts or {})

    async def _send_pending(self, intent: Intent) -> None:
        markup = keyboard(intent.id)
        for chat_id in self._chats:
            try:
                try:
                    sent = await self._send(chat_id, pending_text(intent), markup=markup)
                except TelegramBadRequest as exc:
                    _log.warning("telegram_text_rejected", intent_id=intent.id, error=exc.message)
                    sent = await self._send(
                        chat_id, pending_fallback(intent), markup=markup, plain=True
                    )
                await self._store.add(intent.id, chat_id, sent.message_id)
            except Exception:
                _log.exception("telegram_send_failed", chat_id=chat_id, intent_id=intent.id)

    async def _edit_decided(self, intent: Intent) -> None:
        for chat_id, message_id in await self._store.for_intent(intent.id):
            try:
                try:
                    await self._edit(chat_id, message_id, decided_text(intent))
                except TelegramBadRequest as exc:
                    if _NOT_MODIFIED in exc.message:
                        continue
                    _log.warning("telegram_text_rejected", intent_id=intent.id, error=exc.message)
                    await self._edit(chat_id, message_id, decided_fallback(intent), plain=True)
            except Exception:
                _log.exception("telegram_edit_failed", chat_id=chat_id, intent_id=intent.id)

    async def _send(
        self,
        chat_id: int,
        text: str,
        *,
        markup: InlineKeyboardMarkup | None = None,
        plain: bool = False,
        silent: bool = False,
    ) -> Message:
        return await _rate_limited(
            lambda: self._bot.send_message(
                chat_id,
                text,
                reply_markup=markup,
                parse_mode=None if plain else Default("parse_mode"),
                # None, а не False: поле не попадает в запрос.
                disable_notification=silent or None,
            )
        )

    async def _edit(self, chat_id: int, message_id: int, text: str, *, plain: bool = False) -> None:
        await _rate_limited(
            lambda: self._bot.edit_message_text(
                text=text,
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=None,
                parse_mode=None if plain else Default("parse_mode"),
            )
        )

    async def _send_alert(self, message: str, details: dict[str, object]) -> None:
        text = alert_text(message, details)
        for chat_id in self._chats:
            try:
                await self._send(chat_id, text)
            except Exception:
                _log.exception("telegram_alert_failed", chat_id=chat_id)

    async def _send_bypass(self, counts: Mapping[str, int]) -> None:
        # Без звука — см. ApprovalNotifier.notify_bypass.
        text = bypass_text(counts)
        for chat_id in self._chats:
            try:
                await self._send(chat_id, text, markup=bypass_keyboard(), silent=True)
            except Exception:
                _log.exception("telegram_bypass_failed", chat_id=chat_id)


async def _rate_limited[T](call: Callable[[], Awaitable[T]]) -> T:
    # Ждать здесь верно: единственный воркер, а лимит Telegram общий на бота.
    for _ in range(RATE_LIMIT_RETRIES):
        try:
            return await call()
        except TelegramRetryAfter as exc:
            _log.warning("telegram_rate_limited", retry_after=exc.retry_after)
            await asyncio.sleep(min(exc.retry_after, MAX_RETRY_AFTER))
    return await call()
