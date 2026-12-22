from __future__ import annotations

from datetime import UTC, datetime

from aff.shared.ids import IdPrefix, new_id


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UlidIdGenerator:
    def new(self, prefix: IdPrefix) -> str:
        return new_id(prefix)
