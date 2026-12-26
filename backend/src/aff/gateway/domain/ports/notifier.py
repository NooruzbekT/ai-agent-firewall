from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from aff.gateway.domain.entities.intent import Intent


class ApprovalNotifier(Protocol):
    """Вызывается только после коммита транзакции; сбои не должны влиять на состояние."""

    async def notify_pending(self, intent: Intent) -> None: ...

    async def notify_decided(self, intent: Intent) -> None: ...

    async def notify_alert(self, message: str, details: Mapping[str, object]) -> None:
        """Возврат без исключения — тревога принята, повторы доставки берёт на себя канал."""
        ...

    async def notify_bypass(self, counts: Mapping[str, int]) -> None:
        """Сводка попыток обхода по коннекторам; не должна отвлекать от заявок."""
        ...
