from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Final

from aff.gateway.application.audit import ADMIN_ACTOR
from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.services.risk_scorer import AMOUNT_FIELD, COUNTERPARTY_FIELD
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus, Reversibility
from aff.gateway.domain.value_objects.preview import DiffItem
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.infrastructure.notifications.telegram.text import (
    MAX_TEXT,
    Times,
    as_number,
    bold,
    clean,
    clip,
    code,
    inert,
    lines,
    number,
    paragraphs,
    quote,
    raw_value,
    shorten,
    without_markup,
)
from aff.gateway.infrastructure.notifications.telegram.wording import (
    CLOSED,
    EXECUTION_TIME,
    FACTOR_IRREVERSIBLE,
    FACTOR_WOULD_FAIL,
    MAX_ID,
    RISK,
    Headline,
    Mark,
    failure_text,
    field_label,
    headline,
    human_reasons,
    mark,
    risk_factor,
    taint_sources,
    value_text,
)
from aff.shared.jsontypes import JsonObject, JsonValue

# Бюджеты в сырых символах; на худшем входе без исходных значений укладываются в MAX_TEXT.
MAX_FIELDS = 700
MAX_FIELD_LINES = 10
MAX_DIFF_LINES = 6
MAX_VALUE = 40
MAX_REASONS = 250
MAX_FACTORS = 200
MAX_AGENT_WORDS = 300
MAX_SOURCES = 160
MAX_RAW = 600
MAX_RAW_LINES = 12
MAX_RULES = 160
YOU = "вы"
# Общий логин дашборда, а не имя человека.
DEFAULT_OPERATOR = "web:operator"

# Значок, итог, пояснение; итог после решения человека, если он другой, — в _AFTER_APPROVAL.
_OUTCOMES: Final[Mapping[IntentStatus, tuple[str, str, str]]] = {
    IntentStatus.REJECTED: ("❌", "Отклонено", ""),
    IntentStatus.APPROVED: ("✅", "Одобрено", "Ждём, пока агент исполнит"),
    IntentStatus.EXECUTING: ("✅", "Одобрено, исполняется", ""),
    IntentStatus.EXECUTED: ("✅", "Исполнено", ""),
    IntentStatus.ROLLED_BACK: ("↩️", "Исполнено и откачено", ""),
    IntentStatus.UNKNOWN: (
        "❓",
        "Исход неизвестен",
        "Система не подтвердила результат, шлюз перепроверяет",
    ),
    IntentStatus.EXPIRED: ("⌛", "Истекло без решения", "Агент получил отказ"),
    IntentStatus.CANCELLED: ("↩️", "Агент отозвал заявку", ""),
    IntentStatus.INVALIDATED: ("⛔", "Закрыто шлюзом", "Правила теперь запрещают это действие"),
}
_AFTER_APPROVAL: Final[Mapping[IntentStatus, tuple[str, str, str]]] = {
    IntentStatus.EXPIRED: (
        "⌛",
        "Не исполнено",
        "Одобрено, но агент не успел: разрешение истекло",
    ),
    IntentStatus.CANCELLED: ("↩️", "Агент отозвал заявку", "Отозвана после одобрения"),
    IntentStatus.INVALIDATED: (
        "⛔",
        "Закрыто после одобрения",
        "Разрешение больше не действует",
    ),
}

type FindSpec = Callable[[ActionName], ActionSpec | None]


def needs_confirmation(intent: Intent) -> bool:
    """Второе нажатие — только там, где ошибка дорога: на каждой заявке его жали бы не глядя.
    Операцию, которая не пройдёт, нажатие лишь проверяет заново."""
    return intent.preview.would_succeed and (
        intent.risk.level in (RiskLevel.HIGH, RiskLevel.CRITICAL)
        or intent.preview.reversibility is Reversibility.IRREVERSIBLE
        or bool(taint_sources(intent))
    )


@dataclass(frozen=True, slots=True)
class Cards:
    """Тексты о заявках. Всё, что пришло от агента или из систем, проходит `clean`,
    а в разметку попадает через `inert`, `bold` и `code`."""

    find_spec: FindSpec
    times: Times

    def headline(self, intent: Intent) -> Headline:
        return headline(intent, self.find_spec(intent.action))

    def subject(self, intent: Intent) -> str:
        return f"{inert(self.headline(intent).text)} · код {code(intent.binding_code)}"

    def pending(self, intent: Intent, now: datetime) -> str:
        spec, title = self.find_spec(intent.action), self.headline(intent)
        sources = taint_sources(intent)
        icon = "⚠️" if sources else RISK[intent.risk.level][0]
        changes, derived = self._changes(intent, title, spec, None)
        # Пока заявка ждёт, `updated_at` сдвигает только новый предпросмотр.
        updated = intent.updated_at > intent.created_at
        return _with_details(
            intent,
            derived,
            lines(
                [
                    f"{icon} {bold(title.text)}",
                    _taint_warning(sources),
                    self._deadline(intent, now),
                    "🔄 Данные изменились, пока заявка ждала. Проверьте её заново."
                    if updated
                    else "",
                    _would_fail(intent),
                ]
            ),
            lines([_params(intent, spec, title), changes]),
            lines(
                [
                    _why(intent),
                    _risk(intent, spec, tainted=bool(sources)),
                    _undo(intent),
                    _agent_words("Агент объясняет", intent.reason),
                ]
            ),
        )

    def closed(self, intent: Intent, operation: Operation | None, chat_id: int) -> str:
        icon, outcome, note = _outcome(intent, operation)
        title = self.headline(intent)
        done = intent.status is IntentStatus.EXECUTED
        spec = self.find_spec(intent.action)
        changes, derived = self._changes(intent, title, spec, operation) if done else ("", [])
        words = intent.cancel_reason if intent.status is IntentStatus.CANCELLED else None
        return _with_details(
            intent,
            derived,
            lines(
                [
                    f"{icon} {bold(outcome)}",
                    inert(title.text),
                    inert(note),
                    self._decision(intent, chat_id),
                    _agent_words("Агент объясняет отзыв", words),
                ]
            ),
            changes,
        )

    def reminder(self, intent: Intent, now: datetime) -> str:
        left = Times.left(intent.expires_at, now) if intent.expires_at else ""
        return lines(
            [
                f"⏰ {bold('Заявка ждёт решения')} · {left}",
                inert(self.headline(intent).text),
                f"Код {code(intent.binding_code)}. Без решения агент получит отказ.",
            ]
        )

    def _deadline(self, intent: Intent, now: datetime) -> str:
        ident = f"Код {code(intent.binding_code)}"
        if intent.expires_at is None:
            return ident
        until, left = self.times.clock(intent.expires_at), Times.left(intent.expires_at, now)
        return f"{ident} · до {until} · {left}"

    def _decision(self, intent: Intent, chat_id: int) -> str:
        ident = f"Код {code(intent.binding_code)}"
        if intent.decided_by is None or intent.decided_at is None:
            return f"{ident} · закрыта в {self.times.clock(intent.updated_at)}"
        verb = "отклонил" if intent.status is IntentStatus.REJECTED else "одобрил"
        who = inert(decided_by(intent.decided_by, chat_id))
        ending = "и" if who == YOU else ""
        return f"{ident} · {verb}{ending} {who} в {self.times.clock(intent.decided_at)}"

    def _changes(
        self,
        intent: Intent,
        title: Headline,
        spec: ActionSpec | None,
        operation: Operation | None,
    ) -> tuple[str, list[str]]:
        """Блок изменений и производные от них строки — для подробностей."""
        done = intent.status is IntentStatus.EXECUTED
        facts = _facts(intent.preview.diff, operation) if done else None
        # Число клиентов в заголовке выгрузки — тоже прогноз: в итоге скрыты только параметры.
        hidden = title.covered & intent.params.keys() if done else title.covered
        diff = _shown_diff(intent, hidden)
        main, derived = _split_derived(diff[:MAX_DIFF_LINES])

        def row(item: DiffItem) -> str:
            if facts is None:
                return self._change(item, spec, done=False)
            return self._change(replace(item, after=facts[item.path]), spec, done=True)

        rows = [row(item) for item in main]
        if len(diff) > MAX_DIFF_LINES:
            rows.append(f"…и ещё изменений: {len(diff) - MAX_DIFF_LINES}")
        heading = "Ожидалось при одобрении" if done else "Что изменится"
        if facts is not None:
            heading = "После операции"
        return lines([bold(heading), *rows]) if rows else "", [row(item) for item in derived]

    def _change(self, item: DiffItem, spec: ActionSpec | None, *, done: bool) -> str:
        """`done` — `after` из ответа системы; `before` остаётся прогнозом и не показывается."""
        key, _, field = item.path.rpartition(".")
        owner = clip(clean(key), MAX_ID)
        if (at := _mark_time(item)) is not None:
            text = inert(_mark_text(item, mark(field, spec), done=done))
            when = f" ({self.times.moment(at)})" if isinstance(at, datetime) else ""
            text = f"{inert(owner)}: {text}" if owner else text[0].upper() + text[1:]
            return f"{text}{when}"
        label = field_label(field, spec)
        name = inert(f"{owner}, {label.lower()}" if owner else label)
        after = bold(shorten(value_text(field, item.after), MAX_VALUE))
        if done or (not key and item.before is None):
            return f"{name}: {after}"
        before = inert(shorten(value_text(field, item.before), MAX_VALUE))
        delta = _delta(item)
        note = f" ({'+' if delta > 0 else ''}{number(delta)})" if delta is not None else ""
        return f"{name}: {before} → {after}{note}"


def decided_by(actor: str, chat_id: int) -> str:
    if actor == f"telegram:{chat_id}":
        return YOU
    if actor in (ADMIN_ACTOR, DEFAULT_OPERATOR):
        return "оператор в дашборде"
    channel, _, user = actor.partition(":")
    if channel == "web":
        return f"{clip(clean(user), MAX_ID)} в дашборде"
    return f"администратор {clip(clean(user), 20)}" if channel == "telegram" else clean(actor)[:40]


def _taint_warning(sources: Sequence[str]) -> str:
    if not sources:
        return ""
    names = inert(clip(", ".join(sources), MAX_SOURCES))
    return quote(
        f"{bold('Возможна подмена задания.')} Перед заявкой агент прочитал чужой текст: "
        f"{names}. Одобряйте, только если сами ждали это действие."
    )


def _would_fail(intent: Intent) -> str:
    if intent.preview.would_succeed:
        return ""
    reason = f": {inert(failure_text(intent.preview.error))}" if intent.preview.error else ""
    return f"❗ {bold('Сейчас операция не пройдёт')}{reason}"


def _params(intent: Intent, spec: ActionSpec | None, title: Headline) -> str:
    """Все параметры, кроме целиком показанных в заголовке. У каждого своя доля места: длинное
    значение одного не вытеснит другое."""
    hidden = {k for k in title.covered if len(raw_value(intent.params.get(k))) <= MAX_ID}
    order = {f.name: n for n, f in enumerate(spec.fields)} if spec else {}
    names = sorted(intent.params.keys() - hidden, key=lambda n: (order.get(n, len(order)), n))
    shown = names[:MAX_FIELD_LINES]
    share = MAX_FIELDS // max(len(shown), 1) - 2
    rows = []
    for name in shown:
        label = field_label(name, spec)
        text = shorten(value_text(name, intent.params[name]), max(share - len(label), 40))
        rows.append(f"{inert(label)}: {code(text)}")
    if len(names) > len(shown):
        rows.append(f"❗ Не показано параметров: {len(names) - len(shown)}. Они в дашборде.")
    return lines(rows)


def _facts(diff: Sequence[DiffItem], operation: Operation | None) -> dict[str, JsonValue] | None:
    """Поля предпросмотра в ответе системы; None — ответ назвал не все."""
    if operation is None:
        return None
    facts: dict[str, JsonValue] = {}
    for item in diff:
        owner, _, field = item.path.rpartition(".")
        record = _record(operation.result, owner)
        if field not in record:
            return None
        facts[item.path] = record[field]
    return facts


def _record(result: JsonObject, owner: str) -> Mapping[str, JsonValue]:
    """Запись по её номеру: `{"accounts": {"ACC-1": {…}}}` или `{"customer": {"id": "CUS-1"}}`."""
    if not owner:
        return result
    for part in result.values():
        if isinstance(part, Mapping):
            if isinstance(found := part.get(owner), Mapping):
                return found
            if part.get("id") == owner:
                return part
    return {}


def _shown_diff(intent: Intent, hidden: Collection[str]) -> list[DiffItem]:
    # У отказавшей проверки нет «после»: разница показала бы удаление всего.
    if not intent.preview.would_succeed:
        return []
    params = intent.params
    return [
        d
        for d in intent.preview.diff
        if d.path not in hidden and (d.path not in params or params[d.path] != d.after)
    ]


def _split_derived(diff: Sequence[DiffItem]) -> tuple[list[DiffItem], list[DiffItem]]:
    """Число, изменившееся у той же записи ровно на столько же, что и уже показанное, ничего
    не добавляет: счётчик потраченного повторяет списание с баланса."""
    main: list[DiffItem] = []
    derived: list[DiffItem] = []
    seen: set[tuple[str, Decimal]] = set()
    for item in diff:
        owner, delta = item.path.rpartition(".")[0], _delta(item)
        if owner and delta and (owner, abs(delta)) in seen:
            derived.append(item)
            continue
        main.append(item)
        if delta:
            seen.add((owner, abs(delta)))
    return main, derived


def _delta(item: DiffItem) -> Decimal | None:
    old, new = as_number(item.before), as_number(item.after)
    return None if old is None or new is None else new - old


def _mark_time(item: DiffItem) -> datetime | str | None:
    """Время поля, которое появляется или исчезает целиком; None — это не отметка времени."""
    before, after = item.before, item.after
    value = after if before is None else before if after is None else None
    if value == EXECUTION_TIME:
        return EXECUTION_TIME
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    # Без пояса момент неизвестен: значение покажет обычная строка.
    return at if at.tzinfo else None


def _mark_text(item: DiffItem, words: Mark, *, done: bool) -> str:
    if item.before is None:
        return words.was_set if done else words.will_set
    return words.was_cleared if done else words.will_clear


def _why(intent: Intent) -> str:
    reasons = human_reasons(intent)
    if not reasons:
        return ""
    return f"{bold('Почему спрашиваем:')} {inert(clip('. '.join(reasons), MAX_REASONS))}"


def _risk(intent: Intent, spec: ActionSpec | None, *, tainted: bool) -> str:
    _, level = RISK[intent.risk.level]
    factors = clip(", ".join(_factors(intent)), MAX_FACTORS)
    text = f"{level}, {intent.risk.score} из 100"
    title = "Риск:"
    if tainted:
        # Оценка не видит источник задания: просто «низкий» под меткой успокаивал бы зря.
        counted = spec and (spec.hint(AMOUNT_FIELD) or spec.hint(COUNTERPARTY_FIELD))
        title = "Риск суммы и получателя:" if counted else "Риск без учёта чужого текста:"
    return f"{bold(title)} {inert(text + (': ' + factors if factors else ''))}"


def _factors(intent: Intent) -> list[str]:
    """Без двух, о которых карточка говорит отдельной строкой."""
    apart = {FACTOR_IRREVERSIBLE, FACTOR_WOULD_FAIL}
    return [risk_factor(f) for f in intent.risk.factors if f not in apart]


def _undo(intent: Intent) -> str:
    if intent.preview.reversibility is Reversibility.IRREVERSIBLE:
        return f"❗ {bold('Отменить будет нельзя')}"
    return f"{bold('Откат:')} возможен после исполнения"


def _agent_words(title: str, words: str | None) -> str:
    if not words:
        return ""
    text = inert(shorten(clean(words), MAX_AGENT_WORDS))
    return quote(f"{bold(f'{title}, не проверено:')} {text}")


def _with_details(intent: Intent, derived: Sequence[str], *blocks: str) -> str:
    """Свёрнутая цитата отделена рамкой, пустая строка перед ней не нужна."""
    body = paragraphs(*blocks)
    text = lines([body, _details(intent, [*derived, *_raw_params(intent)])])
    if len(without_markup(text)) <= MAX_TEXT:
        return text
    short = [*derived, "Исходные значения не поместились, они в дашборде"]
    return lines([body, _details(intent, short)])


def _raw_params(intent: Intent) -> list[str]:
    items = sorted(intent.params.items())
    shown = items[:MAX_RAW_LINES]
    share = MAX_RAW // max(len(shown), 1) - 3
    rows = []
    for raw_name, value in shown:
        name = clip(clean(raw_name), MAX_ID)
        rows.append(
            f"{inert(name)} = {inert(shorten(raw_value(value), max(share - len(name), 40)))}"
        )
    if len(items) > len(rows):
        rows.append(f"не показано: {len(items) - len(rows)}")
    return rows


def _details(intent: Intent, rows: Sequence[str]) -> str:
    rules = clip(", ".join(clean(r) for r in intent.decision.matched_rules), MAX_RULES)
    return quote(
        lines(
            [
                f"{bold('Подробности')} · {code(clip(clean(str(intent.action)), MAX_ID))}",
                *rows,
                f"Правила: {inert(rules)}" if rules else "",
                f"Агент: {inert(clip(clean(intent.agent_id), MAX_ID))}",
                f"Заявка: {code(clip(clean(intent.id), MAX_ID))}",
            ]
        ),
        collapsed=True,
    )


def _outcome(intent: Intent, operation: Operation | None) -> tuple[str, str, str]:
    if operation is not None and intent.status is IntentStatus.EXECUTED:
        if operation.status is OperationStatus.ROLLING_BACK:
            return "⏳", "Откатываем", ""
        if operation.status is OperationStatus.ROLLBACK_FAILED:
            return "❗", "Откат не удался", _because(operation.compensation_result)
    if intent.status is IntentStatus.FAILED:
        return "❗", "Не исполнено", _because(operation.result if operation else None)
    if intent.decided_by is not None and intent.status in _AFTER_APPROVAL:
        icon, outcome, note = _AFTER_APPROVAL[intent.status]
        if intent.closed_reason is not None:
            note = CLOSED[intent.closed_reason]
        return icon, outcome, note
    if intent.status is IntentStatus.UNKNOWN and operation and _reconcile_stopped(operation):
        return "❓", "Исход неизвестен", "Сверка остановлена, проверьте в дашборде"
    return _OUTCOMES.get(intent.status, ("📌", str(intent.status), ""))


def _reconcile_stopped(operation: Operation) -> bool:
    state = operation.reconcile
    return any(at is not None for at in (state.stopped_at, state.blocked_at, state.closed_at))


def _because(result: JsonObject | None) -> str:
    error = (result or {}).get("error")
    return f"Причина: {failure_text(error)}" if error else ""
