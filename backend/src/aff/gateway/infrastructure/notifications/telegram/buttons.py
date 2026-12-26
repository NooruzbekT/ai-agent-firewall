from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from aiogram.enums import ButtonStyle
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.infrastructure.notifications.telegram.cards import needs_confirmation
from aff.gateway.infrastructure.notifications.telegram.text import clip
from aff.gateway.infrastructure.notifications.telegram.wording import Headline

APPROVE: Final = "approve"
CONFIRM: Final = "ok"
BACK: Final = "back"
REJECT: Final = "reject"
SHOW_CARD: Final = "card"
SHOW_BYPASS: Final = "bypass:show"
PAGE: Final = "page"
# Двойное касание попадает в уже сменившуюся клавиатуру раньше, чем её успевают прочесть.
CONFIRM_DELAY: Final = timedelta(seconds=1)
MAX_LABEL: Final = 44
CODES_IN_ROW: Final = 4

# Bot API ограничивает callback_data 64 байтами: 2 + 30 + 16 + 11 и три двоеточия.
_ID = r"(?P<id>[A-Za-z0-9_]{1,30})"
_CALLBACK_RE: Final = re.compile(
    rf"(?P<kind>approve|ok):{_ID}:(?P<version>[0-9a-f]{{16}})(?::(?P<at>[0-9a-f]{{1,12}}))?"
    rf"|(?P<plain>reject|back|card):(?P<plain_id>[A-Za-z0-9_]{{1,56}})"
)

_PAGE_RE: Final = re.compile(rf"{PAGE}:(\d{{1,4}})")


@dataclass(frozen=True, slots=True)
class Press:
    """`version` — отпечаток предпросмотра, который видел человек."""

    kind: str
    intent_id: str
    version: str = ""
    armed_at_ms: int = 0

    def too_fast(self, now: datetime) -> bool:
        return _millis(now) - self.armed_at_ms < CONFIRM_DELAY // timedelta(milliseconds=1)


def parse_press(data: str | None) -> Press | None:
    match = _CALLBACK_RE.fullmatch(data or "")
    if match is None:
        return None
    if match["plain"]:
        return Press(match["plain"], match["plain_id"])
    if (match["kind"] == CONFIRM) != (match["at"] is not None):
        return None
    return Press(match["kind"], match["id"], match["version"], int(match["at"] or "0", 16))


def parse_page(data: str) -> int:
    match = _PAGE_RE.fullmatch(data)
    return int(match[1]) if match else 0


def card_keyboard(intent: Intent, title: Headline, dashboard: str | None) -> InlineKeyboardMarkup:
    data = f"{APPROVE}:{intent.id}:{intent.preview.version}"
    # Зелёная кнопка зовёт нажать; там, где нужно сначала прочесть, она обычная.
    if not intent.preview.would_succeed:
        approve = _button("Проверить ещё раз", data)
    elif needs_confirmation(intent):
        approve = _button(f"Одобрить {title.noun} …", data)
    else:
        approve = _button(f"Одобрить {title.noun}", data, ButtonStyle.SUCCESS)
    return _rows([approve], [_reject(intent), *_link(intent.id, dashboard)])


def confirm_keyboard(
    intent: Intent, title: Headline, dashboard: str | None, now: datetime
) -> InlineKeyboardMarkup:
    """Порядок строк — защита от промаха: на месте прежней «Одобрить» остаётся либо
    подтверждение с паузой, либо «Назад», но никогда не «Отклонить»."""
    confirm = _button(
        f"Да, {title.verb}",
        f"{CONFIRM}:{intent.id}:{intent.preview.version}:{_millis(now):x}",
        ButtonStyle.SUCCESS,
    )
    back = _button("← Назад", f"{BACK}:{intent.id}")
    return _rows([confirm], [back], [_reject(intent), *_link(intent.id, dashboard)])


def pending_keyboard(intents: Sequence[Intent], page: int, pages: int) -> InlineKeyboardMarkup:
    codes = [_button(i.binding_code, f"{SHOW_CARD}:{i.id}") for i in intents]
    rows = [codes[n : n + CODES_IN_ROW] for n in range(0, len(codes), CODES_IN_ROW)]
    moves = [_button("← Назад", f"{PAGE}:{page - 1}")] if page else []
    if page + 1 < pages:
        moves.append(_button("Дальше →", f"{PAGE}:{page + 1}"))
    return _rows(*rows, *([moves] if moves else []))


def bypass_keyboard() -> InlineKeyboardMarkup:
    return _rows([_button("Показать попытки", SHOW_BYPASS)])


def alert_keyboard(intent_id: object, dashboard: str | None) -> InlineKeyboardMarkup | None:
    link = _link(intent_id, dashboard) if intent_id else []
    return _rows(link) if link else None


def _reject(intent: Intent) -> InlineKeyboardButton:
    return _button("Отклонить", f"{REJECT}:{intent.id}", ButtonStyle.DANGER)


def _link(intent_id: object, dashboard: str | None) -> list[InlineKeyboardButton]:
    if dashboard is None:
        return []
    return [InlineKeyboardButton(text="В дашборде", url=f"{dashboard}/intents/{intent_id}")]


def _button(text: str, data: str, style: ButtonStyle | None = None) -> InlineKeyboardButton:
    if len(data.encode()) > 64:
        raise ValueError(f"callback data is too long: {data!r}")
    return InlineKeyboardButton(text=clip(text, MAX_LABEL), callback_data=data, style=style)


def _rows(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


def _millis(at: datetime) -> int:
    return int(at.timestamp() * 1000)
