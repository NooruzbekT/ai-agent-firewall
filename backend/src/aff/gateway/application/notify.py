from __future__ import annotations

from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime, timedelta

from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.logging import get_logger

_log = get_logger(__name__)
ALERT_MARK_TTL = timedelta(days=30)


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
    """Одна тревога на ключ: повторяемый сбой не должен топить заявки в чате.
    Отметка ставится после того, как тревога принята: дубль лучше потери."""
    try:
        async with uow(read_only=True) as tx:
            if await tx.kv.get(key) is not None:
                return
    except Exception:
        _log.exception("alert_mark_unreadable", key=key)
    try:
        await notifier.notify_alert(message, details)
        async with uow() as tx:
            await tx.kv.set(key, "sent", expires_at=datetime.now(UTC) + ALERT_MARK_TTL)
            await tx.commit()
    except Exception:
        _log.exception("alert_failed", key=key)
