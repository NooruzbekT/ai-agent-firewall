from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final

from aiogram.types import BotCommand, InlineKeyboardMarkup

from aff.gateway.application.admin.summary import Summary
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.infrastructure.notifications.telegram.buttons import pending_keyboard
from aff.gateway.infrastructure.notifications.telegram.cards import Cards
from aff.gateway.infrastructure.notifications.telegram.text import (
    Times,
    bold,
    code,
    duration,
    inert,
    lines,
    number,
    paragraphs,
    plural,
    quote,
)
from aff.gateway.infrastructure.notifications.telegram.wording import (
    RISK,
    system_label,
    taint_sources,
)

ADMIN_IDS_ENV: Final = "TELEGRAM_ADMIN_CHAT_IDS"
MAX_LISTED: Final = 8

COMMANDS: Final = [
    BotCommand(command="pending", description="Что ждёт моего решения"),
    BotCommand(command="status", description="Всё ли работает"),
    BotCommand(command="help", description="Как читать карточки"),
    BotCommand(command="id", description="Мой номер для настройки доступа"),
]
SHORT_DESCRIPTION: Final = "Заявки агента, которые решает человек: одобрить или отклонить."
DESCRIPTION: Final = (
    "Агент просит разрешения на рискованные действия: переводы, удаление клиентов, выгрузку "
    "данных. Сюда приходит карточка с суммой, получателем и последствиями; решение — кнопкой."
)

HELP: Final = paragraphs(
    bold("Как читать карточку"),
    lines(
        [
            "🟢 🟡 🟠 🔴 — риск: от низкого до критического",
            "⚠️ — агент прочитал чужие данные, задание могли подменить",
        ]
    ),
    "Прежде чем одобрить, сверьте сумму, получателя и код: тот же код виден в дашборде "
    "и в ответе агента.",
    "Если риск высокий, действие нельзя отменить или стоит ⚠️, одобрение нужно подтвердить "
    "вторым нажатием. «Отклонить» срабатывает сразу.",
    "Объяснение агента — только его слова: шлюз их не проверяет.",
    "/pending — ждут решения\n/status — состояние шлюза",
)
HINT: Final = "Решения — кнопками под карточкой. /pending — что ждёт"


def start_text(user_id: int, *, admin: bool) -> str:
    ident = f"Ваш номер: {code(str(user_id))}"
    if not admin:
        return paragraphs(
            f"🔒 {bold('У вас нет доступа к заявкам')}",
            f"{ident}\nПередайте его администратору шлюза: номер добавляют в "
            f"{code(ADMIN_IDS_ENV)}.",
        )
    return paragraphs(
        f"🛡️ {bold('Здесь вы решаете, что агенту можно')}",
        "Когда агент захочет сделать что-то рискованное, придёт карточка: что изменится, "
        "почему спрашиваем и сколько времени на решение. Без вашего решения действие не "
        "исполнится.",
        "/pending — ждут решения\n/status — состояние шлюза\n/help — как читать карточки",
        ident,
    )


def pending_list(
    intents: Sequence[Intent], cards: Cards, now: datetime, page: int = 0, damaged: int = 0
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Кнопка поднимает карточку вниз чата: ссылок на сообщения в личном чате с ботом нет.
    Список успевает укоротиться: вместо исчезнувшей страницы показывается последняя."""
    note = ""
    if damaged:
        one, many = "заявка повреждена в базе и не показана", "повреждены в базе и не показаны"
        found = plural(damaged, one, f"заявки {many}", f"заявок {many}")
        note = f"{'Ещё ' if intents else ''}{found}, проверьте журнал"
    if not intents and note:
        return note, None
    if not intents:
        return f"✅ {bold('Ничего не ждёт решения')}", None
    pages = -(-len(intents) // MAX_LISTED)
    page = min(page, pages - 1)
    first = page * MAX_LISTED
    shown = intents[first : first + MAX_LISTED]
    rows = []
    for intent in shown:
        icon = "⚠️" if taint_sources(intent) else RISK[intent.risk.level][0]
        left = Times.left(intent.expires_at, now) if intent.expires_at else ""
        rows.append(
            f"{icon} {code(intent.binding_code)} · {left}\n{inert(cards.headline(intent).text)}"
        )
    if pages > 1:
        last = first + len(shown)
        rows.append(f"Показаны {first + 1}–{last} из {len(intents)}, срочные сначала.")
    count = plural(len(intents), "заявка ждёт", "заявки ждут", "заявок ждут")
    return (
        paragraphs(bold(f"{count} решения"), *rows, note, "Открыть карточку по коду:"),
        pending_keyboard(shown, page, pages),
    )


def status_text(summary: Summary) -> str:
    unknown = summary.operations.get(OperationStatus.UNKNOWN, 0)
    broken = summary.operations.get(OperationStatus.ROLLBACK_FAILED, 0)
    systems: dict[str, bool] = {}
    for resource in summary.resources:
        ok = resource.error is None
        systems[resource.connector] = systems.get(resource.connector, True) and ok
    healthy = summary.audit.valid and all(systems.values()) and not unknown and not broken
    return paragraphs(
        f"✅ {bold('Всё работает')}" if healthy else f"⚠️ {bold('Нужно внимание')}",
        lines(
            [
                f"Ждут решения: {summary.intents.get(IntentStatus.PENDING_APPROVAL, 0)}",
                f"❗ Исход неизвестен: {unknown}" if unknown else "",
                f"❗ Откат не удался: {broken}" if broken else "",
            ]
        ),
        lines(
            [
                *(
                    f"{inert(system_label(name))}: {'отвечает' if ok else '❗ не отвечает'}"
                    for name, ok in sorted(systems.items())
                ),
                f"Журнал: {'цел' if summary.audit.valid else '❗ нарушен'}",
            ]
        ),
        _day(summary),
    )


def _day(summary: Summary) -> str:
    stats = summary.approvals
    if not stats.decided:
        decided = "За сутки решений не было"
    else:
        median = stats.median_decision_seconds
        pace = f", обычно решаете за {duration(median)}" if median is not None else ""
        decided = f"За сутки одобрено {stats.approved}, отклонено {stats.rejected}{pace}"
    return quote(
        lines(
            [
                decided,
                f"Попыток обойти шлюз за всё время: {number(summary.bypass_attempts)}",
                f"Запросов агента за всё время: {number(summary.agent_requests)}",
            ]
        )
    )
