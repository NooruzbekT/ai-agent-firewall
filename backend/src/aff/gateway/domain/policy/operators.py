from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from functools import lru_cache

from aff.gateway.domain.policy.model import Operator
from aff.shared.jsontypes import JsonObject, JsonValue


class OperatorError(Exception):
    """Условие нельзя вычислить; evaluator делает fail closed."""


class _Missing:
    pass


MISSING = _Missing()

type Actual = JsonValue | _Missing


def lookup(params: JsonObject, path: str) -> Actual:
    current: JsonValue = params
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return MISSING
        current = current[part]
    return current


def as_number(value: JsonValue) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | float):
        return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    return None


def kind(value: JsonValue) -> str:
    if isinstance(value, bool):
        return "bool"
    if as_number(value) is not None:
        return "number"
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    return "list"


def _equal(a: JsonValue, b: JsonValue) -> bool:
    ka, kb = kind(a), kind(b)
    if ka != kb:
        raise OperatorError(f"type mismatch: {ka} field compared with {kb} value")
    na, nb = as_number(a), as_number(b)
    if na is not None and nb is not None:
        return na == nb
    return a == b


def _any_equal(actual: JsonValue, items: Sequence[JsonValue]) -> bool:
    # Без раннего выхода: тип проверяется у каждого элемента, иначе ошибка в политике
    # проявлялась бы в зависимости от порядка значений.
    results = [_equal(actual, item) for item in items]
    return any(results)


def _as_list(value: JsonValue, what: str) -> Sequence[JsonValue]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise OperatorError(f"{what} must be a list")
    return value


def _compare(
    actual: JsonValue, expected: JsonValue, check: Callable[[Decimal, Decimal], bool]
) -> bool:
    a, e = as_number(actual), as_number(expected)
    if a is None or e is None:
        raise OperatorError("numeric comparison needs numbers")
    try:
        return check(a, e)
    except ArithmeticError as exc:
        raise OperatorError(f"numbers cannot be compared: {exc}") from exc


@lru_cache(maxsize=256)
def _regex(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def apply(op: Operator, actual: Actual, expected: JsonValue) -> bool:
    """Отсутствующее поле никогда не выполняет условие."""
    if isinstance(actual, _Missing):
        return False
    match op:
        case Operator.EQ:
            return _equal(actual, expected)
        case Operator.NE:
            return not _equal(actual, expected)
        case Operator.GT:
            return _compare(actual, expected, lambda a, e: a > e)
        case Operator.GTE:
            return _compare(actual, expected, lambda a, e: a >= e)
        case Operator.LT:
            return _compare(actual, expected, lambda a, e: a < e)
        case Operator.LTE:
            return _compare(actual, expected, lambda a, e: a <= e)
        case Operator.IN:
            return _any_equal(actual, _as_list(expected, "value"))
        case Operator.NOT_IN:
            return not _any_equal(actual, _as_list(expected, "value"))
        case Operator.CONTAINS_ANY:
            wanted = _as_list(expected, "value")
            found = [_any_equal(item, wanted) for item in _as_list(actual, "field")]
            return any(found)
        case Operator.MATCHES:
            if not isinstance(actual, str) or not isinstance(expected, str):
                raise OperatorError("matches needs strings")
            return _regex(expected).fullmatch(actual) is not None
        case Operator.PRESENT:
            return True
