from __future__ import annotations

from collections.abc import Awaitable, Mapping

from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.logging import get_logger

_log = get_logger(__name__)


async def notify_safely(call: Awaitable[None], what: str, **context: object) -> None:
    """Уведомления идут после коммита; их сбой не должен менять исход."""
    try:
        await call
    except Exception:
        _log.exception("notification_failed", notification=what, **context)


async def alert_once(
    uow: UnitOfWorkFactory,
    notifier: ApprovalNotifier,
    key: str,
    message: str,
    details: Mapping[str, object],
) -> None:
    """Одна тревога на ключ: повторяемый сбой не должен топить заявки в очереди Telegram.
    Если отметку записать не удалось, тревога всё равно уходит: дубль лучше потери."""
    try:
        async with uow() as tx:
            if await tx.kv.get(key) is not None:
                return
            await tx.kv.set(key, "sent")
            await tx.commit()
    except Exception:
        _log.exception("alert_mark_failed", key=key)
    await notify_safely(notifier.notify_alert(message, details), "alert", key=key)
