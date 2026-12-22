from __future__ import annotations

from enum import StrEnum

from ulid import ULID


class IdPrefix(StrEnum):
    INTENT = "int"
    TOKEN = "tok"
    OPERATION = "op"
    EVENT = "evt"
    RUN = "run"
    REQUEST = "req"


def new_id(prefix: IdPrefix) -> str:
    return f"{prefix}_{ULID()}"


def has_prefix(value: str, prefix: IdPrefix) -> bool:
    return value.startswith(f"{prefix}_") and len(value) > len(prefix) + 1
