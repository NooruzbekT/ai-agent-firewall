from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.infrastructure.notifications.telegram.text import (
    Times,
    bold,
    clean,
    clip,
    code,
    inert,
    lines,
    paragraphs,
    plural,
    quote,
)
from aff.gateway.infrastructure.notifications.telegram.wording import (
    FIELDS,
    error_text,
    failure_text,
    system_label,
)

MAX_MESSAGE = 200
MAX_DETAILS = 10
MAX_NAME = 40
MAX_VALUE = 120
MAX_CONNECTORS = 20
MAX_METHOD = 16
MAX_PATH = 100
MAX_CLIENT = 45


@dataclass(frozen=True, slots=True)
class _Advice:
    critical: bool
    risk: str
    action: str


_ROLLBACK = _Advice(
    True,
    "изменения остались в силе: деньги или данные не вернулись.",
    "откройте операцию в дашборде и повторите откат.",
)
_OUTDATED = _Advice(
    True,
    _ROLLBACK.risk,
    "посмотрите, кто изменил данные, и верните нужное вручную: повторный откат тоже не пройдёт.",
)
_JOURNAL = _Advice(
    True,
    "записям журнала пока нельзя верить: базу правили в обход шлюза.",
    "остановите агента, сохраните копию базы и сверьте её с якорями журнала.",
)
_ADVICE: Final[Mapping[str, _Advice]] = {
    "audit_check_failed": _Advice(
        True,
        "пока проверка не проходит, подмену записей не заметить.",
        "посмотрите лог шлюза и запустите проверку журнала в дашборде.",
    ),
    "params_mismatch": _Advice(
        True,
        "заявку изменили в базе в обход шлюза; исполнилась ли операция, неизвестно.",
        "остановите агента и сравните операцию с состоянием системы.",
    ),
    "rollback_interrupted": _ROLLBACK,
    "state_changed": _OUTDATED,
    "audit_chain": _JOURNAL,
    "audit_anchor": _JOURNAL,
    "audit_state": _JOURNAL,
    "late_success": _Advice(
        True,
        "действие могли запросить ещё раз и исполнить дважды.",
        "сравните операцию с состоянием системы; лишнюю откатите в дашборде.",
    ),
    "policy_blocked": _Advice(
        False,
        "неизвестно, исполнилась ли операция; сам шлюз её больше не повторит.",
        "проверьте систему и запустите сверку операции в дашборде.",
    ),
    "reconcile_window_closed": _Advice(
        False,
        "неизвестно, исполнилась ли операция; сам шлюз её больше не проверит.",
        "проверьте систему и запустите сверку операции в дашборде.",
    ),
}
_LABELS: Final[Mapping[str, str]] = {
    "operation_id": "Операция",
    "intent_id": "Заявка",
    "action": "Действие",
    "seq": "Запись журнала",
    "mismatched": "Расхождений",
}


def alert_text(
    message: str, details: Mapping[str, object], at: datetime, times: Times, subject: str = ""
) -> str:
    """Что случилось, чем грозит, что сделать. Совет — только для известных кодов. `subject` —
    готовая разметка: о какой операции речь."""
    reason, error = details.get("reason"), details.get("error")
    # Без кода причины приходит только неудачный откат; `error` — почему он не удался.
    known = str(reason or error).partition(":")[0]
    advice = _ADVICE.get(known, _ROLLBACK if error and not reason else None)
    # Для журнала причина уже названа в заголовке.
    cause = ""
    if advice is not _JOURNAL and (reason or error):
        cause = error_text(reason) if reason else failure_text(error)
    icon = "🚨" if advice is None or advice.critical else "⚠️"
    hidden = {"reason", "error", *(("action",) if subject else ())}
    rows = [
        f"{inert(_LABELS.get(key) or FIELDS.get(key) or clip(clean(key), MAX_NAME))}: "
        f"{code(clip(clean(str(value)), MAX_VALUE))}"
        for key, value in list(details.items())[:MAX_DETAILS]
        if key not in hidden
    ]
    return paragraphs(
        lines([f"{icon} {bold(clip(clean(message), MAX_MESSAGE))}", subject]),
        lines(
            [
                f"{bold('Причина:')} {inert(cause)}" if cause else "",
                f"{bold('Чем грозит:')} {advice.risk}" if advice else "",
                f"{bold('Что сделать:')} {advice.action}" if advice else "",
            ]
        ),
        quote(lines([f"Случилось: {times.moment(at)}", *rows])),
    )


def bypass_text(counts: Mapping[str, int]) -> str:
    shown = sorted(counts.items())[:MAX_CONNECTORS]
    systems = [f"{inert(system_label(name))} — {count}" for name, count in shown]
    if len(counts) > len(shown):
        systems.append(f"ещё систем: {len(counts) - len(shown)}")
    attempts = plural(sum(counts.values()), "попытка", "попытки", "попыток")
    return paragraphs(
        f"🔒 {bold(f'Обход шлюза отклонён: {attempts}')}\n{', '.join(systems)}",
        lines(
            [
                "Кто-то обращался к системам напрямую, без разрешения шлюза. Ничего не изменилось.",
                f"{bold('Что сделать:')} если это не ваша проверка, найдите источник по адресу.",
            ]
        ),
    )


def bypass_details(records: Sequence[AuditRecord], times: Times) -> str:
    if not records:
        return "Попыток обхода в журнале нет."
    return paragraphs(
        f"🔒 {bold('Последние попытки обхода')}",
        *(_attempt(record.event.data, times) for record in records),
    )


def _attempt(data: Mapping[str, object], times: Times) -> str:
    def part(key: str, limit: int) -> str:
        return clip(clean(str(data.get(key) or "—")), limit)

    try:
        at = datetime.fromisoformat(str(data.get("occurred_at")))
    except ValueError:
        when = "время неизвестно"
    else:
        when = times.moment(at)
    return lines(
        [
            f"{inert(system_label(part('connector', MAX_NAME)))} · {when}",
            f"{inert(error_text(part('reason', MAX_NAME)))}, "
            f"адрес {code(part('client', MAX_CLIENT))}",
            code(f"{part('method', MAX_METHOD)} {part('path', MAX_PATH)}"),
        ]
    )
