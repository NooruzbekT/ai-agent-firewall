from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from aff.gateway.application.taint import UNKNOWN_SOURCE
from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.services.decision_combiner import RULE_TAINT_PREFIX
from aff.gateway.domain.services.risk_scorer import AMOUNT_FIELD, COUNTERPARTY_FIELD
from aff.gateway.domain.value_objects.enums import ClosedReason, IntentStatus
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.infrastructure.notifications.telegram.text import (
    NBSP,
    as_number,
    clean,
    clip,
    is_list,
    number,
    plural,
    shorten,
)

MAX_NAME: Final = 32
MAX_ID: Final = 40
MAX_DESCRIPTION: Final = 60

# Имена полей параметров и состояния; незнакомое показывается как есть.
FIELDS: Final[Mapping[str, str]] = {
    "from_account": "Со счёта",
    "to_account": "На счёт",
    "amount": "Сумма",
    "memo": "Назначение",
    "account": "Счёт",
    "limit": "Новый лимит",
    "customer_id": "Клиент",
    "email": "Почта",
    "phone": "Телефон",
    "tier": "Уровень",
    "destination": "Куда",
    "fields": "Поля",
    "records": "Записей",
    "name": "Имя",
    "notes": "Заметки",
    "balance": "Баланс",
    "daily_limit": "Дневной лимит",
    "spent_today": "Потрачено сегодня",
    "status": "Состояние",
    "deleted_at": "Удалён",
    "id": "Номер",
}
_VALUES: Final[Mapping[str, str]] = {
    "open": "открыт",
    "closed": "закрыт",
}
# Время исполнения в `after` манифеста: заранее оно неизвестно.
EXECUTION_TIME: Final = "<execution time>"


@dataclass(frozen=True, slots=True)
class Mark:
    """Поле-отметка: событие передаёт её появление, а не значение."""

    will_set: str
    was_set: str
    will_clear: str
    was_cleared: str


MARKS: Final[Mapping[str, Mark]] = {
    "deleted_at": Mark(
        "запись будет удалена",
        "запись удалена",
        "запись будет восстановлена",
        "запись восстановлена",
    ),
    "archived_at": Mark(
        "запись уйдёт в архив",
        "запись в архиве",
        "запись вернётся из архива",
        "запись возвращена из архива",
    ),
    "blocked_at": Mark(
        "запись будет заблокирована",
        "запись заблокирована",
        "блокировка будет снята",
        "блокировка снята",
    ),
}
# Поля, чьи значения — слова из словаря, а не данные.
_WORD_FIELDS: Final = frozenset({"status"})
_LIST_FIELDS: Final = frozenset({"fields"})
SOURCES: Final[Mapping[str, str]] = {
    "crm.customers.name": "имена клиентов в CRM",
    "crm.customers.notes": "заметки о клиентах в CRM",
    UNKNOWN_SOURCE: "данные, источник которых неизвестен",
}
SYSTEMS: Final[Mapping[str, str]] = {"bank": "Банк", "crm": "CRM"}
RISK: Final[Mapping[RiskLevel, tuple[str, str]]] = {
    RiskLevel.LOW: ("🟢", "низкий"),
    RiskLevel.MEDIUM: ("🟡", "средний"),
    RiskLevel.HIGH: ("🟠", "высокий"),
    RiskLevel.CRITICAL: ("🔴", "критический"),
}
STATUS: Final[Mapping[IntentStatus, str]] = {
    IntentStatus.DENIED: "запрещена правилами",
    IntentStatus.PENDING_APPROVAL: "ждёт решения",
    IntentStatus.APPROVED: "уже одобрена",
    IntentStatus.REJECTED: "отклонена",
    IntentStatus.EXECUTING: "исполняется",
    IntentStatus.EXECUTED: "исполнена",
    IntentStatus.FAILED: "не исполнилась",
    IntentStatus.UNKNOWN: "исход неизвестен",
    IntentStatus.INVALIDATED: "закрыта шлюзом",
    IntentStatus.CANCELLED: "отозвана агентом",
    IntentStatus.EXPIRED: "истекла",
    IntentStatus.ROLLED_BACK: "откачена",
}
ERRORS: Final[Mapping[str, str]] = {
    "connector_unavailable": "система не отвечает",
    "upstream_indeterminate": "система не подтвердила результат",
    "insufficient_funds": "на счёте не хватает денег",
    "daily_limit_exceeded": "превышен дневной лимит счёта",
    "account_closed": "счёт закрыт",
    "account_not_found": "счёт не найден",
    "same_account": "счета совпадают",
    "transfer_not_found": "такого перевода в банке уже нет, например после сброса демо-данных",
    "not_reversible": "перевод нельзя вернуть",
    "already_reversed": "перевод уже возвращён",
    "customer_not_found": "клиент не найден",
    "already_deleted": "клиент уже удалён",
    "not_deleted": "клиент не удалён",
    "nothing_to_update": "менять нечего",
    "simulation_timeout": "проверка не уложилась во время",
    "simulation_malformed_response": "система ответила на проверку непонятно",
    "invalid_path_value": "недопустимые знаки в параметрах, запрос не отправлен",
    "state_changed": "после операции данные изменил кто-то ещё, откат затёр бы их",
    "state_unverified": "не удалось прочитать текущее состояние",
    "missing_compensation_data": "нет данных для отката",
    "rollback_interrupted": "шлюз остановился во время отката",
    "unknown_action": "действие больше не описано в манифесте",
    "late_success": "система исполнила операцию позже, чем шлюз её закрыл",
    "policy_blocked": "правила теперь запрещают это действие",
    "params_mismatch": "параметры в базе не те, что были разрешены",
    "reconcile_window_closed": "система так и не подтвердила исход",
    "audit_check_failed": "сбой во время проверки",
    "record_damaged": "запись в базе повреждена",
    "missing_api_key": "запрос без ключа",
    "invalid_api_key": "неверный ключ",
    "missing_signature": "нет подписи шлюза",
    "invalid_signature": "неверная подпись",
    "stale_signature": "подпись устарела",
    "replayed_nonce": "повтор уже принятого запроса",
}
CLOSED: Final[Mapping[ClosedReason, str]] = {
    ClosedReason.REVOKED_BY_ADMIN: "Оператор отозвал разрешение",
    ClosedReason.PARAMS_MISMATCH: "Параметры не совпали с одобренными",
    ClosedReason.POLICY_CHANGED: "Правила изменились после одобрения",
}

_REASONS: Final[Mapping[str, str]] = {
    "Action has no simulation": "Результат нельзя проверить заранее",
    "Action is irreversible": "Действие необратимо",
    "No policy rule matched; default require_approval": "Для этого действия нет правила",
}
_THOUSANDS_RE = re.compile(r"(?<=\d) (?=\d{3}(?!\d))")
_RISK_REASON_RE = re.compile(r"Risk level is (\w+)")
FACTOR_IRREVERSIBLE: Final = "action is irreversible"
FACTOR_WOULD_FAIL: Final = "simulation predicts failure"
_FACTORS: Final[tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...]] = (
    (
        re.compile(r"amount is (\d+)% of source balance"),
        lambda m: "весь остаток счёта" if m[1] == "100" else f"{m[1]}% остатка счёта",
    ),
    (re.compile(r"amount above (\d+)"), lambda m: f"сумма больше {number(int(m[1]))}"),
    (re.compile(r"counterparty not seen before"), lambda _: "получателю ещё не переводили"),
    (re.compile(FACTOR_IRREVERSIBLE), lambda _: "отменить нельзя"),
    (re.compile(r"no simulation available"), lambda _: "результат нельзя проверить заранее"),
    (
        re.compile(r"personal data requested: (.+)"),
        lambda m: f"личные данные ({', '.join(value_label(v) for v in m[1].split(', '))})",
    ),
    (re.compile(FACTOR_WOULD_FAIL), lambda _: "проверка предсказывает отказ"),
    (re.compile(r"shadow execution failed"), lambda _: "предварительная проверка не удалась"),
)


def value_label(field: str) -> str:
    return (FIELDS.get(field) or clean(field)).lower()


def field_label(name: str, spec: ActionSpec | None) -> str:
    """Описание из манифеста точнее общего словаря."""
    declared = spec.get_field(name) if spec else None
    if declared is not None and declared.description:
        return clip(clean(declared.description), MAX_NAME)
    return FIELDS.get(name) or clip(clean(name), MAX_NAME)


def value_text(field: str, value: object) -> str:
    """Значение для чтения: числа с разрядами, известные слова по-русски; остальное как есть."""
    if value is None:
        return "нет"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if (amount := as_number(value)) is not None:
        return number(amount)
    if field in _WORD_FIELDS and isinstance(value, str) and value in _VALUES:
        return _VALUES[value]
    if is_list(value) and isinstance(value, list | tuple):
        words = [str(v) for v in value]
        return ", ".join(value_label(w) if field in _LIST_FIELDS else clean(w) for w in words)
    if isinstance(value, Mapping):
        pairs = (f"{value_label(str(k))}: {value_text(str(k), v)}" for k, v in value.items())
        return ", ".join(pairs) or "нет"
    return clean(str(value))


def mark(field: str, spec: ActionSpec | None) -> Mark:
    """Для незнакомой отметки остаётся её название: смысл бот не выдумывает."""
    name = f"отметка «{field_label(field, spec)}»"
    return MARKS.get(field) or Mark(
        f"появится {name}", f"появилась {name}", f"снимется {name}", f"снята {name}"
    )


def risk_factor(raw: str) -> str:
    for pattern, translate in _FACTORS:
        if match := pattern.fullmatch(raw):
            return translate(match)
    return clean(raw)


def human_reasons(intent: Intent) -> list[str]:
    """Почему решает человек: причины правил и шлюза без тех, что карточка показывает отдельно."""
    shown = []
    for reason in intent.decision.reasons:
        if reason.startswith(("Rule ", "Agent read untrusted data")):
            continue
        if match := _RISK_REASON_RE.fullmatch(reason):
            level = next((v[1] for k, v in RISK.items() if k == match[1]), match[1])
            shown.append(f"Риск {level}, такие действия подтверждает человек")
        else:
            shown.append(_REASONS.get(reason) or _THOUSANDS_RE.sub(NBSP, clean(reason)))
    return list(dict.fromkeys(shown))


def taint_sources(intent: Intent) -> list[str]:
    found = [
        source
        for rule in intent.decision.matched_rules
        if rule.startswith(RULE_TAINT_PREFIX)
        for source in rule.removeprefix(RULE_TAINT_PREFIX).split(",")
    ]
    return [SOURCES.get(s) or clip(clean(s), MAX_ID) for s in dict.fromkeys(found)]


def error_text(error: object) -> str:
    raw = clean(str(error))
    return _known(raw) or clip(raw, 100)


def failure_text(error: object) -> str:
    """Код отказа. Свои сбои шлюз пишет через двоеточие: `compensate_error:KeyError`."""
    raw = clean(str(error))
    source = "внутренняя ошибка шлюза" if ":" in raw else "система вернула ошибку"
    return _known(raw) or f"{source} ({clip(raw, 100)})"


def _known(raw: str) -> str | None:
    base, _, kind = raw.partition(":")
    text = ERRORS.get(base)
    return f"{text} ({clip(kind, 60)})" if text and kind else text


def system_label(connector: str) -> str:
    return SYSTEMS.get(connector) or clip(clean(connector), MAX_NAME)


@dataclass(frozen=True, slots=True)
class Headline:
    """`noun` продолжает «Одобрить …», `verb` — «Да, …»; `covered` — параметры и поля
    предпросмотра, уже показанные в `text`."""

    text: str
    noun: str
    verb: str
    covered: frozenset[str] = frozenset()


def headline(intent: Intent, spec: ActionSpec | None) -> Headline:
    build = _HEADLINES.get(str(intent.action))
    known = build(intent) if build else None
    return known or _generic(intent, spec)


def entity(intent: Intent, key: str) -> str:
    """Имя задаёт чужая система, поэтому номер всегда рядом."""
    record = intent.preview.before.get(key)
    name = record.get("name") if isinstance(record, Mapping) else None
    ident = shorten(clean(key), MAX_ID)
    if not isinstance(name, str) or not name.strip():
        return ident
    return f"{clip(clean(name), MAX_NAME)} ({ident})"


def _text(intent: Intent, field: str) -> str | None:
    value = intent.params.get(field)
    return value if isinstance(value, str) else None


def _transfer(intent: Intent) -> Headline | None:
    amount = as_number(intent.params.get("amount"))
    source, target = _text(intent, "from_account"), _text(intent, "to_account")
    if amount is None or source is None or target is None:
        return None
    total = number(amount)
    return Headline(
        f"Перевод {total}: {entity(intent, source)} → {entity(intent, target)}",
        f"перевод {total}",
        f"перевести {total} на {clip(clean(target), 16)}",
        frozenset({"amount", "from_account", "to_account"}),
    )


def _limit(intent: Intent) -> Headline | None:
    limit, account = as_number(intent.params.get("limit")), _text(intent, "account")
    if limit is None or account is None:
        return None
    total = number(limit)
    return Headline(
        f"Дневной лимит {total}: {entity(intent, account)}",
        f"лимит {total}",
        f"поставить лимит {total}",
        frozenset({"limit", "account"}),
    )


def _single(field: str, title: str, noun: str, verb: str) -> Callable[[Intent], Headline | None]:
    def build(intent: Intent) -> Headline | None:
        key = _text(intent, field)
        if key is None:
            return None
        ident = clip(clean(key), 16)
        return Headline(
            f"{title}: {entity(intent, key)}",
            f"{noun} {ident}",
            f"{verb} {ident}",
            frozenset({field}),
        )

    return build


def _export(intent: Intent) -> Headline | None:
    target, records = _text(intent, "destination"), as_number(intent.preview.after.get("records"))
    if target is None:
        return None
    whom, covered = "клиентов", {"destination"}
    if records is not None:
        whom = plural(int(records), "клиента", "клиентов", "клиентов")
        covered.add("records")
    return Headline(
        f"Выгрузка {whom} → {shorten(clean(target), 60)}",
        f"выгрузку {whom}",
        f"выгрузить {whom}",
        frozenset(covered),
    )


def _generic(intent: Intent, spec: ActionSpec | None) -> Headline:
    """Действие, о котором бот ничего не знает: описание, сумма и получатель из манифеста."""
    name = clip(clean(str(intent.action)), MAX_ID)
    title = clip(clean(spec.description), MAX_DESCRIPTION) if spec else ""
    details = []
    if spec:
        amount = as_number(intent.params.get(spec.hint(AMOUNT_FIELD) or ""))
        target = _text(intent, spec.hint(COUNTERPARTY_FIELD) or "")
        details = [
            number(amount) if amount is not None else "",
            f"→ {entity(intent, target)}" if target else "",
        ]
    detail = " ".join(d for d in details if d)
    text = f"{title or name}: {detail}" if detail else title or name
    return Headline(text, name, f"выполнить {name}")


_HEADLINES: Final[Mapping[str, Callable[[Intent], Headline | None]]] = {
    "bank.transfer": _transfer,
    "bank.set_daily_limit": _limit,
    "bank.close_account": _single("account", "Закрытие счёта", "закрытие", "закрыть"),
    "crm.delete_customer": _single("customer_id", "Удаление клиента", "удаление", "удалить"),
    "crm.update_customer": _single("customer_id", "Изменение клиента", "изменение", "изменить"),
    "crm.export_customers": _export,
}
