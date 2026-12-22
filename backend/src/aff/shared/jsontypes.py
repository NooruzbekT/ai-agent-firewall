from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

type JsonScalar = str | int | float | bool | Decimal | None
type JsonValue = JsonScalar | Sequence[JsonValue] | Mapping[str, JsonValue]
type JsonObject = Mapping[str, JsonValue]
