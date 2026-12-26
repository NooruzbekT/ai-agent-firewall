from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime

from aff.gateway.domain.value_objects.preview import Preview
from aff.shared.jsontypes import JsonValue


def changed_paths(shown: Preview, fresh: Preview) -> tuple[str, ...]:
    """Что изменилось с момента показа предпросмотра.

    Две разные метки времени на одном месте изменением не считаются: `updated_at` или время
    расчёта новые при каждой симуляции, и заявку нельзя было бы одобрить никогда. Появление и
    исчезновение метки (`deleted_at`) — изменение.
    """
    paths: list[str] = []
    if shown.would_succeed != fresh.would_succeed:
        paths.append("would_succeed")
    if shown.error != fresh.error:
        paths.append("error")
    paths.extend(_differences(shown.before, fresh.before, "before"))
    paths.extend(_differences(shown.after, fresh.after, "after"))
    return tuple(paths)


def _differences(old: JsonValue, new: JsonValue, path: str) -> Iterator[str]:
    if isinstance(old, Mapping) and isinstance(new, Mapping):
        for key in sorted(old.keys() | new.keys()):
            if key in old and key in new:
                yield from _differences(old[key], new[key], f"{path}.{key}")
            else:
                yield f"{path}.{key}"
        return
    left, right = _items(old), _items(new)
    if left is not None and right is not None and len(left) == len(right):
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            yield from _differences(a, b, f"{path}.{index}")
        return
    if old != new and not (_is_timestamp(old) and _is_timestamp(new)):
        yield path


def _items(value: JsonValue) -> Sequence[JsonValue] | None:
    return None if isinstance(value, str) or not isinstance(value, Sequence) else value


def _is_timestamp(value: JsonValue) -> bool:
    if not isinstance(value, str) or "T" not in value:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True
