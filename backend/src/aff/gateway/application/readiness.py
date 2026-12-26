from __future__ import annotations

import asyncio

from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.logging import get_logger

_log = get_logger(__name__)
TIMEOUT_SECONDS = 2.0


class CheckReadiness:
    """Только своя БД: без неё шлюз не ответит ни на один вызов. Сбой целевой системы шлюз
    отрабатывает отказом, а дашборд нужен как раз тогда. Политика и схема проверены на старте."""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self) -> bool:
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS), self._uow(read_only=True) as uow:
                await uow.kv.get("ready")
        except Exception as exc:
            _log.warning("not_ready", error=type(exc).__name__)
            return False
        return True
