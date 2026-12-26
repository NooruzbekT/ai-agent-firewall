from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aff.shared.ids import IdPrefix, new_id
from aff.shared.logging import get_logger, log_context

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PeriodicJob:
    name: str
    interval_seconds: float
    run: Callable[[], Awaitable[object]]

    def __post_init__(self) -> None:
        if self.interval_seconds <= 0:
            raise ValueError(f"{self.name}: interval must be positive")


class Scheduler:
    """Одна asyncio-задача на job; упавший запуск логируется, следующий всё равно состоится."""

    def __init__(self, jobs: list[PeriodicJob]) -> None:
        self._jobs = tuple(jobs)
        self._tasks: list[asyncio.Task[None]] = []

    @property
    def jobs(self) -> tuple[PeriodicJob, ...]:
        return self._jobs

    def start(self) -> None:
        if self._tasks:
            return
        self._tasks = [
            asyncio.create_task(self._loop(job), name=f"job:{job.name}") for job in self._jobs
        ]

    async def aclose(self) -> None:
        tasks, self._tasks = self._tasks, []
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    @staticmethod
    async def _loop(job: PeriodicJob) -> None:
        while True:
            # Свой id на каждый запуск: его строки лога собираются так же, как строки запроса.
            with log_context(job=job.name, request_id=new_id(IdPrefix.REQUEST)):
                try:
                    await job.run()
                except Exception:
                    _log.exception("background_job_failed")
            await asyncio.sleep(job.interval_seconds)
