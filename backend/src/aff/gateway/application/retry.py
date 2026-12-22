from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from aff.shared.logging import get_logger

FINISH_DELAYS = (0.2, 1.0, 3.0)

_log = get_logger(__name__)


async def persist_outcome[T](write: Callable[[], Awaitable[T]], what: str, **context: object) -> T:
    """Итог вызова цели уже наступил: занятая БД не должна его потерять.

    `write` — целая транзакция, откатываемая при сбое, поэтому повтор безопасен.
    """
    for delay in FINISH_DELAYS:
        try:
            return await write()
        except Exception:
            _log.warning(f"{what}_retry", exc_info=True, **context)
            await asyncio.sleep(delay)
    try:
        return await write()
    except Exception:
        _log.exception(f"{what}_lost", **context)
        raise
