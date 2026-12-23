from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence

from aff.agent.domain.run import Run

MAX_RUNS = 200


class MemoryRunRepository:
    """Сверх `max_runs` вытесняются старейшие завершённые; идущие не вытесняются."""

    def __init__(self, max_runs: int = MAX_RUNS) -> None:
        self._runs: OrderedDict[str, Run] = OrderedDict()
        self._max = max_runs

    def add(self, run: Run) -> None:
        self._runs[run.id] = run
        while len(self._runs) > self._max:
            finished = next((k for k, r in self._runs.items() if not r.is_running), None)
            if finished is None:
                break
            del self._runs[finished]

    def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)

    def recent(self, limit: int) -> Sequence[Run]:
        return list(reversed(self._runs.values()))[:limit]
