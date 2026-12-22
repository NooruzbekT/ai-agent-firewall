from __future__ import annotations

from datetime import datetime
from typing import Protocol

from aff.shared.ids import IdPrefix


class Clock(Protocol):
    def now(self) -> datetime:
        """UTC, timezone-aware."""
        ...


class IdGenerator(Protocol):
    def new(self, prefix: IdPrefix) -> str: ...
