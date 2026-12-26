from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, tzinfo
from decimal import Decimal
from html import escape, unescape
from typing import Final

from aff.shared.text import is_hidden

# Telegram считает лимит в символах после разбора разметки, поэтому бюджет частей сообщения
# задан в сырых символах, до экранирования.
MAX_TEXT: Final = 4096
NBSP: Final = "\u00a0"
_REPLACED = "□"
_SYMBOLS = frozenset({"So", "Sk", "Cn", "Co"})
_TAG_RE = re.compile(r"<[^>]+>")
_DECIMAL_RE = re.compile(r"-?[0-9]{1,15}\.[0-9]{1,2}")
# Адреса, @имена, /команды, #теги и телефоны Telegram сам делает ссылками, но не внутри <code>.
# Разряды сумм разделены NBSP, поэтому за телефон не принимаются.
_LINKABLE_RE = re.compile(
    r"\S*(?:[@/#$\\]|\w[.:][^\W\d]|\d(?:\.\d+){3})\S*|\+?\d(?:[ ().-]{0,3}\d){6,}"
)


def clean(value: str) -> str:
    """Чужой текст одной строкой; то, чем рисуют поддельные строки сообщения (невидимые и
    bidi-символы, эмодзи, лишние диакритики), заменяется видимым знаком."""
    out: list[str] = []
    marks = 0
    for ch in unicodedata.normalize("NFC", " ".join(value.split())):
        category = unicodedata.category(ch)
        marks = marks + 1 if category.startswith("M") else 0
        if not is_hidden(ch) and category not in _SYMBOLS and marks <= 1:
            out.append(ch)
        elif not out or out[-1] != _REPLACED:
            out.append(_REPLACED)
    return "".join(out)


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def shorten(text: str, limit: int) -> str:
    """Начало и конец значения и число скрытых знаков между ними."""
    if len(text) <= limit:
        return text
    room = limit - len(f" […скрыто {len(text)} зн.…] ")
    tail = room // 3
    head = room - tail
    return f"{text[:head]} […скрыто {len(text) - room} зн.…] {text[-tail:]}"


def number(value: Decimal | int) -> str:
    """`-1234.50` -> `−1 234,50`; нулевые копейки не показываются."""
    amount = Decimal(value)
    whole, _, cents = format(abs(amount), "f").partition(".")
    grouped = f"{int(whole):,}".replace(",", NBSP) + (f",{cents}" if cents.strip("0") else "")
    return f"−{grouped}" if amount < 0 else grouped


def as_number(value: object) -> Decimal | None:
    """Деньги приходят из систем строкой с копейками; строка цифр без них может быть номером."""
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal | int):
        return Decimal(value)
    if isinstance(value, str) and _DECIMAL_RE.fullmatch(value):
        return Decimal(value)
    return None


def is_list(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray)


def raw_value(value: object) -> str:
    """Без перевода и округления: для сверки с журналом и системой."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Sequence) and is_list(value):
        return ", ".join(raw_value(v) for v in value)
    if isinstance(value, Mapping):
        return ", ".join(f"{clean(str(k))}: {raw_value(v)}" for k, v in value.items())
    return clean(str(value))


def inert(text: str) -> str:
    """Экранированный текст, в котором Telegram не найдёт ни ссылок, ни команд. Чужие данные
    попадают в сообщение только через `inert`, `bold` и `code`."""
    return _apart(text, escape)


def bold(text: str) -> str:
    """Как `inert`: вложить <code> в <b> нельзя, поэтому они чередуются."""
    return _apart(text, lambda part: f"<b>{escape(part)}</b>")


def _apart(text: str, plain: Callable[[str], str]) -> str:
    parts: list[str] = []
    end = 0
    for match in _LINKABLE_RE.finditer(text):
        parts += [plain(text[end : match.start()]) if match.start() > end else "", code(match[0])]
        end = match.end()
    return "".join([*parts, plain(text[end:]) if end < len(text) else ""])


def code(text: str) -> str:
    return f"<code>{escape(text)}</code>"


def quote(html: str, *, collapsed: bool = False) -> str:
    return f"<blockquote{' expandable' if collapsed else ''}>{html}</blockquote>"


def without_markup(html: str) -> str:
    return unescape(_TAG_RE.sub("", html))


def paragraphs(*blocks: str) -> str:
    return "\n\n".join(block for block in blocks if block)


def lines(rows: Iterable[str]) -> str:
    return "\n".join(row for row in rows if row)


def plural(count: int, one: str, few: str, many: str) -> str:
    tail, teens = count % 10, count % 100
    form = many
    if teens not in (11, 12, 13, 14):
        form = one if tail == 1 else few if tail in (2, 3, 4) else many
    return f"{number(count)} {form}"


def duration(seconds: float) -> str:
    if seconds < 60:
        return f"{max(int(seconds), 0)} с"
    minutes = round(seconds / 60)
    hours, rest = divmod(minutes, 60)
    return " ".join(p for p in (f"{hours} ч" if hours else "", f"{rest} мин" if rest else "") if p)


class Times:
    """`tg-time` показывает время в поясе телефона; `zone` — для клиентов, которые его ещё не
    умеют и видят обычный текст. None — пояс машины шлюза. Внутри <b> этот тег не работает."""

    def __init__(self, zone: tzinfo | None = None) -> None:
        self._zone = zone

    def clock(self, at: datetime) -> str:
        local = at.astimezone(self._zone)
        return _tag(at, "t", f"{local:%H:%M} ({_offset(local)})")

    def moment(self, at: datetime) -> str:
        local = at.astimezone(self._zone)
        return _tag(at, "dt", f"{local:%d.%m.%Y %H:%M} ({_offset(local)})")

    @staticmethod
    def left(until: datetime, now: datetime) -> str:
        return _tag(until, "r", f"ещё {duration((until - now).total_seconds())}")


def _tag(at: datetime, style: str, fallback: str) -> str:
    return f'<tg-time unix="{int(at.timestamp())}" format="{style}">{fallback}</tg-time>'


def _offset(local: datetime) -> str:
    raw = f"{local:%z}"
    sign, hours, minutes = raw[0], int(raw[1:3]), raw[3:5]
    if hours == 0 and minutes == "00":
        return "UTC"
    return f"UTC{sign}{hours}" + (f":{minutes}" if minutes != "00" else "")
