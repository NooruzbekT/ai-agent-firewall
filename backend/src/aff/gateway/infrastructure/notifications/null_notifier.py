from __future__ import annotations

from collections.abc import Mapping

from aff.gateway.domain.entities.intent import Intent


class NullNotifier:
    """Telegram не настроен: одобрение только через веб-дашборд."""

    async def notify_pending(self, intent: Intent) -> None:
        return None

    async def notify_decided(self, intent: Intent) -> None:
        return None

    async def notify_alert(self, message: str, details: Mapping[str, object]) -> None:
        return None

    async def notify_bypass(self, counts: Mapping[str, int]) -> None:
        return None
