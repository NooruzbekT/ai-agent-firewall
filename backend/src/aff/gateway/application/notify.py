from __future__ import annotations

from collections.abc import Awaitable

from aff.shared.logging import get_logger

_log = get_logger(__name__)


async def notify_safely(call: Awaitable[None], what: str, **context: object) -> None:
    """Уведомления идут после коммита; их сбой не должен менять исход."""
    try:
        await call
    except Exception:
        _log.exception("notification_failed", notification=what, **context)
