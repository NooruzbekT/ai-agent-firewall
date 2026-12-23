from __future__ import annotations

from datetime import UTC, datetime

from aff.shared.ids import IdPrefix, new_id


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UlidRunIds:
    def new_run_id(self) -> str:
        return new_id(IdPrefix.RUN)
