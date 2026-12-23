from __future__ import annotations

from collections.abc import Iterable

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.policy.model import Condition, Operator, Policy
from aff.gateway.domain.policy.operators import kind
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonValue

_SCALAR_KIND = {
    FieldType.STR: "string",
    FieldType.ENUM: "string",
    FieldType.DECIMAL: "number",
    FieldType.INT: "number",
    FieldType.BOOL: "bool",
}
_LIST_TYPES = frozenset({FieldType.STR_LIST, FieldType.ENUM_LIST})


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
    """Условия, которые молча не срабатывают или запрещают любой запрос.

    Отсутствующее поле не выполняет условие: deny на необязательном поле обходится его
    пропуском, условие на поле вне схемы не срабатывает никогда. Несовпадение типа значения
    с типом поля даёт OperatorError, то есть deny любого запроса к действию.
    """
    catalog = tuple(specs)
    warnings: list[str] = []
    for rule in policy.rules:
        for condition in rule.conditions:
            top, _, nested = condition.field.partition(".")
            for spec in catalog:
                if not spec.name.matches(rule.action):
                    continue
                field = spec.get_field(top)
                if field is None:
                    warnings.append(
                        f"rule {rule.id}: field {condition.field!r} is not in {spec.name} schema"
                    )
                    continue
                if not field.required:
                    warnings.append(
                        f"rule {rule.id}: field {condition.field!r} is optional in {spec.name};"
                        " the condition does not fire when it is omitted"
                    )
                problem = None if nested else _type_problem(condition, field)
                if problem is not None:
                    warnings.append(
                        f"rule {rule.id}: value {condition.value!r} does not fit {problem}"
                        f" in {spec.name}; matching requests are denied"
                    )
    return tuple(warnings)


def read_warnings(policy: Policy, resources: Iterable[ActionName]) -> tuple[str, ...]:
    known = tuple(resources)
    if known and not policy.reads:
        return ("no reads rules: /v1/read is closed for every agent",)
    return tuple(
        f"read rule {rule.resource}: no connector resource matches it"
        for rule in policy.reads
        if not any(name.matches(rule.resource) for name in known)
    )
