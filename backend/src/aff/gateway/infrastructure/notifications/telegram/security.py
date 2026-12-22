from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from html import escape
from typing import Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from aff.gateway.domain.entities.audit_event import AuditRecord

SHOW_BYPASS: Final = "bypass:show"

# Бюджет в сырых символах, как в format.py: RECENT записей (application.security_events)
# с полями на пределе укладываются в MAX_TEXT (проверено тестом на худшем входе).
MAX_CONNECTORS = 20
MAX_NAME = 32
MAX_REASON = 40
MAX_METHOD = 16
MAX_PATH = 100
MAX_CLIENT = 45


def _safe(value: object, limit: int) -> str:
    """Сначала обрезка, потом экранирование: method и path задаёт тот, кто стучится в систему."""
    text = "—" if value is None else str(value)
    return escape(text if len(text) <= limit else text[: limit - 1] + "…")


def _time(raw: object) -> str:
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return "—"
    if at.tzinfo is not None:
        at = at.astimezone(UTC)
    return at.strftime("%Y-%m-%d %H:%M:%S UTC")


def bypass_text(counts: Mapping[str, int]) -> str:
    shown = sorted(counts.items())[:MAX_CONNECTORS]
    lines = [
        f"🔒 <b>Новые попытки обхода шлюза: {sum(counts.values())}</b>",
        "Прямые запросы к системам отклонены; записи — в журнале аудита.",
        *(f"{_safe(name, MAX_NAME)}: {count}" for name, count in shown),
    ]
    if len(counts) > len(shown):
        lines.append(f"… ещё {len(counts) - len(shown)}")
    return "\n".join(lines)


def bypass_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔍 Последние попытки", callback_data=SHOW_BYPASS)]
        ]
    )


def bypass_details(records: Sequence[AuditRecord]) -> str:
    if not records:
        return "Попыток обхода в журнале нет."
    lines = [f"<b>Последние попытки обхода ({len(records)})</b>"]
    for record in records:
        data = record.event.data
        lines.append(
            f"{_time(data.get('occurred_at'))} <code>{_safe(data.get('connector'), MAX_NAME)}"
            f"</code> {_safe(data.get('reason'), MAX_REASON)}\n"
            f"  {_safe(data.get('method'), MAX_METHOD)} <code>{_safe(data.get('path'), MAX_PATH)}"
            f"</code> от {_safe(data.get('client'), MAX_CLIENT)}"
        )
    return "\n".join(lines)
