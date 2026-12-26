from __future__ import annotations

from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWorkFactory


class PurgeExpiredKeys:
    """Метки заражения и отметки тревог: без очистки их число растёт с каждым сеансом."""

    def __init__(self, *, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self) -> int:
        async with self._uow() as uow:
            purged = await uow.kv.purge_expired(self._clock.now())
            await uow.commit()
        return purged
