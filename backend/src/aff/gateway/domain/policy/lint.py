from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.policy.model import Condition, Operator, Policy, RollingLimit
from aff.gateway.domain.policy.operators import apply, kind
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonValue

_SCALAR_KIND = {
    FieldType.STR: "string",
    FieldType.EMAIL: "string",
    FieldType.PHONE: "string",
    FieldType.ENUM: "string",
    FieldType.DECIMAL: "number",
    FieldType.INT: "number",
    FieldType.BOOL: "bool",
}
_LIST_TYPES = frozenset({FieldType.STR_LIST, FieldType.ENUM_LIST})
_NUMBERS = frozenset({FieldType.DECIMAL, FieldType.INT})
_STRINGS = frozenset(t for t, scalar in _SCALAR_KIND.items() if scalar == "string")


def _type_problem(condition: Condition, field: FieldSpec) -> str | None:
    is_list = field.type in _LIST_TYPES
    scalar = "string" if is_list else _SCALAR_KIND[field.type]
    value = condition.value
    match condition.op:
        case Operator.EQ | Operator.NE:
            expected = "list" if is_list else scalar
            ok = kind(value) == expected and (
                not is_list or all(kind(v) == "string" for v in _items(value))
            )
        case Operator.IN | Operator.NOT_IN:
            ok = not is_list and all(kind(v) == scalar for v in _items(value))
        case Operator.CONTAINS_ANY:
            ok = is_list and all(kind(v) == "string" for v in _items(value))
        case Operator.MATCHES:
            ok = scalar == "string" and not is_list
        case _:
            ok = scalar == "number" and not is_list
    return None if ok else f"{condition.op} on a {field.type} field"


def _items(value: JsonValue) -> tuple[JsonValue, ...]:
    return tuple(value) if isinstance(value, list | tuple) else ()


def schema_warnings(policy: Policy, specs: Iterable[ActionSpec]) -> tuple[str, ...]:
    """Условия, которые обходятся или запрещают любой запрос.

    Отсутствующее поле не выполняет условие: deny на необязательном поле обходится его
    пропуском, а правило по маске не действует там, где поля нет. Несовпадение типа значения
    с типом поля даёт OperatorError, то есть deny любого запроса к действию.
    """
    catalog = tuple(specs)
    warnings: list[str] = []
    for rule in policy.rules:
        for condition in rule.conditions:
            for spec in catalog:
                if not spec.name.matches(rule.action):
                    continue
                field = spec.get_field(condition.field)
                if field is None:
                    warnings.append(
                        f"rule {rule.id}: field {condition.field!r} is not in {spec.name} schema"
                    )
                    continue
                if condition.op is Operator.PRESENT:
                    continue
                if not field.required:
                    warnings.append(
                        f"rule {rule.id}: field {condition.field!r} is optional in {spec.name};"
                        " the condition does not fire when it is omitted"
                    )
                problem = _type_problem(condition, field)
                if problem is not None:
                    warnings.append(
                        f"rule {rule.id}: value {condition.value!r} does not fit {problem}"
                        f" in {spec.name}; matching requests are denied"
                    )
    return tuple(warnings)


def policy_errors(policy: Policy, specs: Iterable[ActionSpec]) -> tuple[str, ...]:
    """Ошибки, а не предупреждения: опечатка в действии, поле или значении enum молча снимает
    запрет; лимит, который нельзя посчитать, запретил бы каждую операцию, а необязательное или
    отрицательное поле дало бы агенту его обойти."""
    catalog = tuple(specs)
    errors: list[str] = []
    for rule in policy.rules:
        matched = [spec for spec in catalog if spec.name.matches(rule.action)]
        if not matched:
            if rule.action != "*":
                errors.append(f"rule {rule.id}: no connector action matches {rule.action!r}")
            continue
        for condition in rule.conditions:
            fields = [f for spec in matched if (f := spec.get_field(condition.field))]
            if fields:
                errors += [f"rule {rule.id}: {p}" for p in _value_problems(condition, fields)]
            else:
                errors.append(
                    f"rule {rule.id}: no action matching {rule.action!r}"
                    f" has field {condition.field!r}"
                )
        if rule.limit is not None:
            errors += [
                f"rule {rule.id}: limit {p}" for p in _limit_problems(rule.limit, matched[0])
            ]
    return tuple(errors)


def _value_problems(condition: Condition, fields: Sequence[FieldSpec]) -> list[str]:
    """Значение enum вне списка: `eq` не сработает никогда, `ne` — сработает всегда."""
    if condition.op is Operator.PRESENT or not all(f.choices for f in fields):
        return []
    choices = {choice for f in fields for choice in f.choices}
    value, name = condition.value, condition.field
    if condition.op is Operator.MATCHES:
        if any(apply(condition.op, choice, value) for choice in choices):
            return []
        return [f"no value of {name!r} matches {value!r}"]
    listed = _items(value) or (value,)
    return [
        f"{item!r} is not a value of {name!r}"
        for item in listed
        if isinstance(item, str) and item not in choices
    ]


def _limit_problems(limit: RollingLimit, spec: ActionSpec) -> list[str]:
    action = spec.name
    problems = []
    if limit.field is not None:
        field = spec.get_field(limit.field)
        if field is None or not field.required or field.type not in _NUMBERS:
            problems.append(f"field {limit.field!r} must be a required number of {action}")
        elif all(bound is None or bound < 0 for bound in (field.gt, field.gte)):
            problems.append(f"field {limit.field!r} must not allow negative values in {action}")
    for name in limit.group_by:
        group = spec.get_field(name)
        if group is None or not group.required or group.type not in _STRINGS:
            problems.append(f"group_by {name!r} must be a required string of {action}")
    return problems


def agent_warnings(policy: Policy, agents: Collection[str]) -> tuple[str, ...]:
    """Не ошибка: правило об агенте переживает отзыв его ключа."""
    named = [(f"rule {rule.id}", rule.agents) for rule in policy.rules]
    named += [(f"read rule {rule.resource}", rule.agents) for rule in policy.reads]
    return tuple(
        f"{label}: agent {agent!r} has no API key"
        for label, listed in named
        for agent in listed or ()
        if agent not in agents
    )


def read_warnings(policy: Policy, resources: Iterable[ActionName]) -> tuple[str, ...]:
    known = tuple(resources)
    if known and not policy.reads:
        return ("no reads rules: /v1/read is closed for every agent",)
    return tuple(
        f"read rule {rule.resource}: no connector resource matches it"
        for rule in policy.reads
        if not any(name.matches(rule.resource) for name in known)
    )
