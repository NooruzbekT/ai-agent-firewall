from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal

from aff.shared.jsontypes import JsonValue


def _decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("non-finite decimal")
    text = str(value)
    # "100" загрузится обратно как int; "100E0" — как Decimal("100") с той же экспонентой.
    return text if any(c in text for c in ".Ee") else f"{text}E0"


def _encode(value: object) -> str:
    if value is None or isinstance(value, bool | int | str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float):
        return json.dumps(value, allow_nan=False)
    if isinstance(value, Decimal):
        return _decimal(value)
    if isinstance(value, Mapping):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"object keys must be str, got {type(key).__name__}")
            parts.append(f"{json.dumps(key, ensure_ascii=False)}:{_encode(item)}")
        return "{" + ",".join(parts) + "}"
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return "[" + ",".join(_encode(v) for v in value) + "]"
    raise TypeError(f"unsupported type for JSON column: {type(value).__name__}")


def dumps(value: JsonValue) -> str:
    """Decimal пишется JSON-числом с точными цифрами и масштабом."""
    return _encode(value)


def _reject_constant(name: str) -> JsonValue:
    raise ValueError(f"{name} is not valid JSON")


def loads(text: str) -> JsonValue:
    """Любое нецелое число возвращается как Decimal, поэтому `250.00` сохраняет два знака."""
    result: JsonValue = json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)
    return result
