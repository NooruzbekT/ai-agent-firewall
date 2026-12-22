from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta

from aff.shared.ids import IdPrefix

DEFAULT_NOW = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self, now: datetime = DEFAULT_NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        self._now += timedelta(seconds=seconds)
        return self._now

    def set(self, now: datetime) -> None:
        self._now = now


class SeqIdGenerator:
    def __init__(self) -> None:
        self._counters: defaultdict[IdPrefix, int] = defaultdict(int)

    def new(self, prefix: IdPrefix) -> str:
        self._counters[prefix] += 1
        return f"{prefix}_{self._counters[prefix]:06d}"
