from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from aff.gateway.domain.value_objects.preview import DiffItem
from aff.shared.jsontypes import JsonObject, JsonValue

HIDDEN = "[hidden]"


def redact(value: JsonValue, visible: frozenset[str], key: str | None = None) -> JsonValue:
    """Структура (ключи, вложенность) сохраняется, конечное значение — только если имя его
    поля в `visible`; элементы списка наследуют имя поля списка."""
    if isinstance(value, Mapping):
        return {str(k): redact(v, visible, str(k)) for k, v in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [redact(v, visible, key) for v in value]
    if key is not None and key in visible:
        return value
    return HIDDEN


def redact_object(value: JsonObject, visible: frozenset[str]) -> JsonObject:
    return {str(k): redact(v, visible, str(k)) for k, v in value.items()}


def visible_diff(diff: Iterable[DiffItem], visible: frozenset[str]) -> tuple[DiffItem, ...]:
    """Пункт по скрытому полю убирается целиком, а не маскируется: пункта нет, когда
    `before == after`, и его наличие выдало бы, совпала ли догадка агента со скрытым значением.
    Поле — последний сегмент пути: `CUS-1.email` — `email`; путь без точки — запись целиком
    (появилась или исчезла), она остаётся с маскировкой вложенных значений."""
    shown = []
    for item in diff:
        _, dot, key = item.path.rpartition(".")
        if not dot:
            shown.append(
                DiffItem(item.path, _record(item.before, visible), _record(item.after, visible))
            )
        elif key in visible:
            before, after = redact(item.before, visible, key), redact(item.after, visible, key)
            shown.append(DiffItem(item.path, before, after))
    return tuple(shown)


def _record(value: JsonValue, visible: frozenset[str]) -> JsonValue:
    return None if value is None else redact(value, visible)
