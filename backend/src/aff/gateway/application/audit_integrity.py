from __future__ import annotations

from dataclasses import dataclass

from aff.gateway.domain.entities.audit_event import AuditAnchor, ChainHead, ChainVerification
from aff.gateway.domain.ports.audit_anchors import AuditAnchorStore
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from aff.shared.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Mismatch:
    broken_at: int | None


class AuditIntegrity:
    """Пустой журнал при старте получает якорь генезиса, поэтому отсутствие якорей —
    признак удаления файла, а не «ещё не успели». Откат файла к старой строке ловится по
    наибольшему seq, который этот процесс уже видел; после перезапуска — только копией в логе.
    """

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        chain: AuditChain,
        anchors: AuditAnchorStore,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._chain = chain
        self._anchors = anchors
        self._clock = clock
        self._highest: int | None = None

    async def start(self) -> None:
        if await self._anchors.latest() is not None:
            return
        async with self._uow(read_only=True) as uow:
            head = await uow.audit.head()
        if head is None:
            await self._append(self._chain.genesis_anchor(self._clock.now()))

    async def verify(self, after: ChainHead | None = None) -> ChainVerification:
        # Якорь читается до снимка БД: якорь, записанный во время проверки, иначе указал бы
        # на запись, которой в снимке ещё нет. `_highest` — до файла: он растёт после записи.
        highest = self._highest
        anchor = await self._anchors.latest()
        async with self._uow(read_only=True) as uow:
            result = await uow.audit.verify(after)
            if not result.valid:
                return result
            mismatch = await self._mismatch(uow, anchor, highest)
        if mismatch is None:
            return result
        return ChainVerification(
            valid=False, checked=result.checked, broken_at=mismatch.broken_at, anchor_mismatch=True
        )

    async def anchor(self) -> None:
        """Фоновая задача. После расхождения новый якорь не пишется: иначе обрезанный хвост
        «узаконил» бы себя следующим якорем."""
        highest = self._highest
        previous = await self._anchors.latest()
        async with self._uow(read_only=True) as uow:
            head = await uow.audit.head()
            mismatch = await self._mismatch(uow, previous, highest)
        if mismatch is not None or previous is None:
            _log.error("audit_anchor_mismatch", broken_at=mismatch.broken_at if mismatch else None)
            return
        self._seen(previous.seq)
        if head is not None and head[0] != previous.seq:
            await self._append(self._chain.anchor(head[0], head[1], self._clock.now()))

    async def _mismatch(
        self, uow: UnitOfWork, anchor: AuditAnchor | None, highest: int | None
    ) -> _Mismatch | None:
        if anchor is None or (highest is not None and anchor.seq < highest):
            return _Mismatch(None)
        if not self._chain.anchor_signed(anchor):
            return _Mismatch(None)
        anchored = GENESIS_HASH if anchor.seq == 0 else await uow.audit.hash_at(anchor.seq)
        if not self._chain.anchor_holds(anchor, anchored):
            return _Mismatch(anchor.seq)
        return None

    async def _append(self, anchor: AuditAnchor) -> None:
        await self._anchors.append(anchor)
        self._seen(anchor.seq)
        # Вторая внешняя копия — в логе процесса: по ней видна откаченная строка файла.
        _log.info("audit_anchor", seq=anchor.seq, hash=anchor.hash)

    def _seen(self, seq: int) -> None:
        if self._highest is None or seq > self._highest:
            self._highest = seq
