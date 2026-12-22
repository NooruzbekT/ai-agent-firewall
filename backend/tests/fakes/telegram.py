from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import EditMessageText, GetMe, GetUpdates, SendMessage, TelegramMethod
from aiogram.types import Chat, Message, Update, User

BOT_TOKEN = "123456:TEST"


def _too_many_requests(method: TelegramMethod[Any]) -> TelegramRetryAfter:
    return TelegramRetryAfter(method=method, message="Too Many Requests", retry_after=0)


class FakeSession(BaseSession):
    """`forbidden` — чаты, отклоняющие сообщения; `reject_html` отклоняет любой текст с
    parse mode; `get_me_errors` бросаются последовательными вызовами getMe; первые
    `rate_limited` отправок и правок получают 429; `updates` отдаются long polling.
    """

    def __init__(
        self,
        forbidden: frozenset[int] = frozenset(),
        *,
        reject_html: bool = False,
        edit_error: str | None = None,
        get_me_errors: Sequence[Exception] = (),
        rate_limited: int = 0,
    ) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self.forbidden = forbidden
        self.reject_html = reject_html
        self.edit_error = edit_error
        self.get_me_errors = list(get_me_errors)
        self.rate_limited = rate_limited
        self.updates: asyncio.Queue[Update] = asyncio.Queue()
        self._recorded = asyncio.Event()
        self._next_id = 100

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 (сигнатура BaseSession)
    ) -> Any:
        if isinstance(method, GetUpdates):
            return await self._next_updates()
        self.calls.append(method)
        self._recorded.set()
        if isinstance(method, GetMe):
            if self.get_me_errors:
                raise self.get_me_errors.pop(0)
            return User(id=1, is_bot=True, first_name="Firewall", username="firewall_bot")
        if isinstance(method, SendMessage | EditMessageText) and self.rate_limited:
            self.rate_limited -= 1
            raise _too_many_requests(method)
        chat_id = getattr(method, "chat_id", None)
        if chat_id in self.forbidden:
            raise TelegramForbiddenError(method=method, message="bot was blocked by the user")
        has_markup = isinstance(method, SendMessage | EditMessageText) and (
            method.parse_mode is not None
        )
        if self.reject_html and has_markup:
            raise TelegramBadRequest(method=method, message="can't parse entities")
        if isinstance(method, EditMessageText) and self.edit_error is not None:
            raise TelegramBadRequest(method=method, message=self.edit_error)
        if isinstance(method, SendMessage):
            self._next_id += 1
            return Message(
                message_id=self._next_id,
                date=datetime.now(UTC),
                chat=Chat(id=int(str(method.chat_id)), type="private"),
                text=method.text,
            )
        return True

    async def _next_updates(self) -> list[Update]:
        try:
            return [await asyncio.wait_for(self.updates.get(), 0.02)]
        except TimeoutError:
            return []

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,  # noqa: ASYNC109 (сигнатура BaseSession)
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes]:
        yield b""

    async def close(self) -> None:
        return None

    def of(self, kind: type[TelegramMethod[Any]]) -> list[Any]:
        return [c for c in self.calls if isinstance(c, kind)]

    async def eventually(self, kind: type[TelegramMethod[Any]], seconds: float = 3.0) -> list[Any]:
        """Ждёт хотя бы одного вызова `kind`."""
        async with asyncio.timeout(seconds):
            while not (calls := self.of(kind)):
                self._recorded.clear()
                await self._recorded.wait()
        return calls


class MemoryStore:
    def __init__(self) -> None:
        self.rows: list[tuple[str, int, int]] = []

    async def add(self, intent_id: str, chat_id: int, message_id: int) -> None:
        self.rows.append((intent_id, chat_id, message_id))

    async def for_intent(self, intent_id: str) -> list[tuple[int, int]]:
        return [(c, m) for i, c, m in self.rows if i == intent_id]
