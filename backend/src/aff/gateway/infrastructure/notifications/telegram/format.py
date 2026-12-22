from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from html import escape
from typing import Final

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.value_objects.enums import IntentStatus

APPROVE: Final = "approve"
REJECT: Final = "reject"
# Bot API ограничивает callback_data 64 байтами.
_CALLBACK_RE = re.compile(r"^(approve|reject):([A-Za-z0-9_]{1,56})$")

# Telegram считает лимит 4096 символов после разбора entities, поэтому бюджет — в сырых
# символах: каждое значение обрезается до экранирования, и секции вместе не превышают
# лимит (проверено тестом на худшем входе).
MAX_TEXT = 4096
MAX_ID = 64
MAX_REASON = 300
MAX_LIST = 300
MAX_PARAMS = 1000
MAX_PARAM_LINES = 25
MAX_DIFF_LINES = 8
MAX_PATH = 60
MAX_VALUE = 60
MAX_ERROR = 200
MAX_ALERT_DETAILS = 10

_RISK = {"low": "🟢", "medium": "🟡", "high": "🟠", "critical": "🔴"}


def callback_data(decision: str, intent_id: str) -> str:
    data = f"{decision}:{intent_id}"
    if _CALLBACK_RE.fullmatch(data) is None:
        raise ValueError(f"cannot encode callback for {intent_id!r}")
    return data


def parse_callback(data: str | None) -> tuple[str, str] | None:
    match = _CALLBACK_RE.fullmatch(data or "")
    return (match[1], match[2]) if match else None


def keyboard(intent_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Одобрить", callback_data=callback_data(APPROVE, intent_id)
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить", callback_data=callback_data(REJECT, intent_id)
                ),
            ]
        ]
    )


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _safe(value: object, limit: int) -> str:
    """Сначала обрезка, потом экранирование: params и причины приходят от агента (HTML-инъекция)."""
    return escape(_clip(_plain(value), limit))


def _plain(value: object) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _params(params: Mapping[str, object]) -> str:
    """Строка на параметр, у каждой своя доля бюджета: длинное значение одного поля не может
    вытолкнуть другое (например, получателя перевода) за обрезку."""
    items = sorted(params.items())
    shown = items[:MAX_PARAM_LINES]
    share = MAX_PARAMS // max(len(shown), 1)
    lines = [_clip(f"{_clip(key, MAX_ID)}: {_plain(value)}", share - 1) for key, value in shown]
    if len(items) > len(shown):
        lines.append(f"… ещё {len(items) - len(shown)}")
    return escape("\n".join(lines))


def _time(at: datetime | None) -> str:
    return at.strftime("%Y-%m-%d %H:%M:%S UTC") if at else "—"


def _body(intent: Intent) -> list[str]:
    risk = intent.risk
    lines = [
        f"Действие: <code>{_safe(str(intent.action), MAX_ID)}</code>",
        f"Агент: <code>{_safe(intent.agent_id, MAX_ID)}</code>",
        f"Риск: {_RISK.get(str(risk.level), '')} {escape(str(risk.level))} ({risk.score}/100)",
    ]
    if risk.factors:
        lines.append("Факторы: " + _safe("; ".join(risk.factors), MAX_LIST))
    if intent.decision.matched_rules:
        lines.append("Правила: " + _safe(", ".join(intent.decision.matched_rules), MAX_LIST))
    if intent.reason:
        lines.append(
            "Обоснование агента (не проверено):\n"
            f"<blockquote>{_safe(intent.reason, MAX_REASON)}</blockquote>"
        )
    lines.append(f"Параметры:\n<pre>{_params(intent.params)}</pre>")
    diff = intent.preview.diff
    if diff:
        shown = [
            f"• {_safe(d.path, MAX_PATH)}: {_safe(d.before, MAX_VALUE)} → "
            f"{_safe(d.after, MAX_VALUE)}"
            for d in diff[:MAX_DIFF_LINES]
        ]
        if len(diff) > MAX_DIFF_LINES:
            shown.append(f"… ещё {len(diff) - MAX_DIFF_LINES}")
        lines.append("Изменения (shadow):\n" + "\n".join(shown))
    elif intent.preview.error:
        lines.append("Shadow: " + _safe(intent.preview.error, MAX_ERROR))
    lines.append(f"ID: <code>{_safe(intent.id, MAX_ID)}</code>")
    return lines


def pending_text(intent: Intent) -> str:
    head = ["🛡 <b>Требуется подтверждение</b>", f"Решить до: {_time(intent.expires_at)}"]
    return "\n".join(head + _body(intent))


def _outcome(intent: Intent) -> tuple[str, str]:
    """(метка, кто и когда), оба — простой текст."""
    who = f"{_clip(intent.decided_by or '—', MAX_ID)}, {_time(intent.decided_at)}"
    match intent.status:
        case IntentStatus.APPROVED:
            return "✅ Одобрено", who
        case IntentStatus.REJECTED:
            return "❌ Отклонено", who
        case IntentStatus.EXPIRED if intent.decided_by:
            return "⌛ Одобрено, но не использовано: разрешение истекло", who
        case IntentStatus.EXPIRED:
            return "⌛ Истекло без решения", _time(intent.updated_at)
        # Из pending заявку закрывает только перепроверка политики на approve.
        case IntentStatus.INVALIDATED if intent.decided_by:
            return (
                "⛔ Закрыто после одобрения: изменились политика или параметры либо токен отозван",
                who,
            )
        case IntentStatus.INVALIDATED:
            return "⛔ Закрыто шлюзом: текущая политика запрещает действие", _time(
                intent.updated_at
            )
        case _:
            return f"📌 Статус: {intent.status}", _time(intent.updated_at)


def decided_text(intent: Intent) -> str:
    label, when = _outcome(intent)
    return "\n".join([f"<b>{escape(label)}</b> — {escape(when)}", *_body(intent)])


def _fallback(first: str, intent: Intent) -> str:
    return "\n".join(
        [
            first,
            f"Действие: {_clip(str(intent.action), MAX_ID)}",
            f"ID: {_clip(intent.id, MAX_ID)}",
            "Подробности — в веб-панели.",
        ]
    )


def pending_fallback(intent: Intent) -> str:
    """Простой текст (без parse mode) на случай, если Telegram отклонит полное сообщение."""
    return _fallback(f"Требуется подтверждение, решить до: {_time(intent.expires_at)}", intent)


def decided_fallback(intent: Intent) -> str:
    label, when = _outcome(intent)
    return _fallback(f"{label} — {when}", intent)


def alert_text(message: str, details: Mapping[str, object]) -> str:
    lines = [f"⚠️ <b>{_safe(message, MAX_ERROR)}</b>"]
    lines += [
        f"{_safe(k, MAX_ID)}: <code>{_safe(v, MAX_ERROR)}</code>"
        for k, v in list(details.items())[:MAX_ALERT_DETAILS]
    ]
    return "\n".join(lines)
