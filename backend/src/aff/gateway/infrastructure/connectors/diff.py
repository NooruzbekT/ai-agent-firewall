from __future__ import annotations

from collections.abc import Mapping

from aff.gateway.domain.value_objects.preview import DiffItem
from aff.shared.jsontypes import JsonValue


def diff_states(before: JsonValue, after: JsonValue, prefix: str = "") -> tuple[DiffItem, ...]:
    """Различия на уровне листьев двух вложенных состояний; пути через точку."""
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        items: list[DiffItem] = []
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}.{key}" if prefix else key
            items.extend(diff_states(before.get(key), after.get(key), path))
        return tuple(items)
    if before == after:
        return ()
    return (DiffItem(prefix or "$", before, after),)
