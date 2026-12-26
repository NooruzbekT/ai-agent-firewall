from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from aff.gateway.domain.errors import DomainError, StorageBusyError
from aff.gateway.domain.ports.system import Clock
from aff.shared.logging import get_logger

_log = get_logger(__name__)
FIRST_RETRY = timedelta(seconds=10)
MAX_RETRY = timedelta(minutes=2)


def retry_pause(attempts: int) -> timedelta:
    # Показатель ограничен: 2**attempts при долгой ручной сверке переполнил бы timedelta.
    return min(FIRST_RETRY * 2 ** min(attempts, 8), MAX_RETRY)


@dataclass(frozen=True, slots=True)
class _Failure:
    attempts: int
    retry_at: datetime


class Isolation:
    """Сбой на одной строке, кроме занятой БД, не останавливает проход фоновой задачи. Пауза
    растёт, потому что до сбоя мог уйти запрос к цели, и живёт в памяти: записать её в
    сбойную строку может не выйти."""

    def __init__(self, clock: Clock, task: str) -> None:
        self._clock = clock
        self._task = task
        self._failures: dict[str, _Failure] = {}

    async def run[T](self, key: str, step: Callable[[str], Awaitable[T]]) -> T | None:
        """None — сбой или пауза после него."""
        failure = self._failures.get(key)
        if failure is not None and self._clock.now() < failure.retry_at:
            return None
        try:
            result = await step(key)
        except Exception as exc:
            attempts = failure.attempts if failure is not None else 0
            self._failures[key] = _Failure(attempts + 1, self._clock.now() + retry_pause(attempts))
            if isinstance(exc, StorageBusyError):
                raise
            _log.warning(
                "row_skipped",
                task=self._task,
                row=key,
                error=type(exc).__name__,
                exc_info=not isinstance(exc, DomainError),
            )
            return None
        self._failures.pop(key, None)
        return result
