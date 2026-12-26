from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import (
    DeleteMessage,
    EditMessageReplyMarkup,
    EditMessageText,
    GetMe,
    GetMyCommands,
    GetMyDescription,
    GetMyShortDescription,
    GetUpdates,
    SendMessage,
    SetMyCommands,
    SetMyDescription,
    SetMyShortDescription,
    TelegramMethod,
)
from aiogram.types import (
    BotCommand,
    BotDescription,
    BotFullInfo,
    BotShortDescription,
    CallbackQuery,
    Chat,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
    Update,
    User,
)

BOT_TOKEN = "123456:TEST"


@dataclass(slots=True)
class Shown:
    """Сообщение, каким его сейчас видит человек."""

    chat_id: int
    message_id: int
    text: str
    markup: InlineKeyboardMarkup | None
    silent: bool = False
    reply_to: int | None = None

    @property
    def buttons(self) -> dict[str, str | None]:
        rows = self.markup.inline_keyboard if self.markup else []
        return {b.text: b.callback_data or b.url for row in rows for b in row}

    def data(self, prefix: str) -> str:
        found = [d for d in self.buttons.values() if d and d.startswith(f"{prefix}:")]
        assert len(found) == 1, self.buttons
        return found[0]


class FakeSession(BaseSession):
    """Чаты в памяти вместо сервера Telegram.

    `forbidden` — чаты, отклоняющие сообщения; `reject_html` отклоняет текст с parse_mode.
    `errors` бросаются по одной вместо отправки, правки или удаления, `lost_replies` — после
    принятой отправки, `get_me_errors` — вызовами getMe.
    """

    def __init__(
        self,
        forbidden: frozenset[int] = frozenset(),
        *,
        reject_html: bool = False,
        errors: Sequence[Exception] = (),
        get_me_errors: Sequence[Exception] = (),
    ) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self.chat: dict[tuple[int, int], Shown] = {}
        self.forbidden = forbidden
        self.reject_html = reject_html
        self.errors = list(errors)
        self.get_me_errors = list(get_me_errors)
        self.lost_replies: list[Exception] = []
        self.commands: list[BotCommand] = []
        self.descriptions = {"long": "", "short": ""}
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
        if isinstance(
            method, SendMessage | EditMessageText | EditMessageReplyMarkup | DeleteMessage
        ):
            return self._parsed(bot, method, self._on_chat(method))
        return self._parsed(bot, method, self._on_profile(method))

    def _parsed(self, bot: Bot, method: TelegramMethod[Any], result: Any) -> Any:
        """Ответ разбирает aiogram, как настоящий: объекты в нём привязаны к боту."""
        many = [_plain(item) for item in result] if isinstance(result, list) else _plain(result)
        content = json.dumps({"ok": True, "result": many})
        return self.check_response(bot, method, 200, content).result

    def _on_chat(
        self, method: SendMessage | EditMessageText | EditMessageReplyMarkup | DeleteMessage
    ) -> Any:
        if self.errors:
            raise self.errors.pop(0)
        chat_id = int(str(method.chat_id))
        if chat_id in self.forbidden:
            blocked: Any = method
            raise TelegramForbiddenError(method=blocked, message="bot was blocked by the user")
        if self.reject_html and getattr(method, "parse_mode", None) is not None:
            rejected: Any = method
            raise TelegramBadRequest(method=rejected, message="can't parse entities")
        if isinstance(method, SendMessage):
            return self._send(method, chat_id)
        shown = self.chat.get((chat_id, method.message_id or 0))
        if isinstance(method, DeleteMessage):
            if shown is None:
                raise TelegramBadRequest(method=method, message="message to delete not found")
            del self.chat[chat_id, shown.message_id]
            return True
        if shown is None:
            raise TelegramBadRequest(method=method, message="message to edit not found")
        markup = method.reply_markup
        text = method.text if isinstance(method, EditMessageText) else shown.text
        if (text, markup) == (shown.text, shown.markup):
            raise TelegramBadRequest(method=method, message="message is not modified")
        shown.text, shown.markup = str(text), markup
        return True

    def _send(self, method: SendMessage, chat_id: int) -> Message:
        self._next_id += 1
        markup = method.reply_markup
        assert markup is None or isinstance(markup, InlineKeyboardMarkup)
        reply = method.reply_parameters
        self.chat[chat_id, self._next_id] = Shown(
            chat_id,
            self._next_id,
            method.text,
            markup,
            bool(method.disable_notification),
            reply.message_id if reply else None,
        )
        if self.lost_replies:
            raise self.lost_replies.pop(0)
        return Message(
            message_id=self._next_id,
            date=datetime.now(UTC),
            chat=Chat(id=chat_id, type="private"),
            text=method.text,
        )

    def _on_profile(self, method: TelegramMethod[Any]) -> Any:
        match method:
            case GetMe():
                if self.get_me_errors:
                    raise self.get_me_errors.pop(0)
                flags = {n: False for n, f in BotFullInfo.model_fields.items() if f.is_required()}
                me = {"id": 1, "is_bot": True, "first_name": "Firewall", "username": "firewall_bot"}
                return BotFullInfo.model_validate(flags | me)
            case GetMyCommands():
                return self.commands
            case SetMyCommands():
                self.commands = method.commands
            case GetMyDescription():
                return BotDescription(description=self.descriptions["long"])
            case SetMyDescription():
                self.descriptions["long"] = method.description or ""
            case GetMyShortDescription():
                return BotShortDescription(short_description=self.descriptions["short"])
            case SetMyShortDescription():
                self.descriptions["short"] = method.short_description or ""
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

    def messages(self, chat_id: int) -> list[Shown]:
        return [m for (chat, _), m in sorted(self.chat.items()) if chat == chat_id]

    async def eventually(
        self, kind: type[TelegramMethod[Any]], seconds: float = 3.0, count: int = 1
    ) -> list[Any]:
        async with asyncio.timeout(seconds):
            while len(calls := self.of(kind)) < count:
                self._recorded.clear()
                await self._recorded.wait()
        return calls

    async def until(self, condition: Callable[[], bool], seconds: float = 3.0) -> None:
        async with asyncio.timeout(seconds):
            while not condition():
                self._recorded.clear()
                await self._recorded.wait()


def _plain(result: Any) -> Any:
    if isinstance(result, TelegramObject):
        return result.model_dump(mode="json", by_alias=True, exclude_none=True)
    return result


def button_press(update_id: int, data: str, *, user_id: int, message_id: int) -> Update:
    chat = Chat(id=user_id, type="private")
    message = Message(message_id=message_id, date=datetime.now(UTC), chat=chat, text="card")
    user = User(id=user_id, is_bot=False, first_name="Admin")
    query = CallbackQuery(
        id=f"cb{update_id}", from_user=user, chat_instance="c", data=data, message=message
    )
    return Update(update_id=update_id, callback_query=query)


def command(update_id: int, text: str, *, user_id: int, chat_type: str = "private") -> Update:
    message = Message(
        message_id=update_id,
        date=datetime.now(UTC),
        chat=Chat(id=user_id if chat_type == "private" else -500, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="U"),
        text=text,
    )
    return Update(update_id=update_id, message=message)
