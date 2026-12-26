from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime

from aff.gateway.domain.entities.audit_event import (
    AuditAnchor,
    AuditEvent,
    ChainHead,
    ChainVerification,
    MismatchReason,
    StateMismatch,
)
from aff.gateway.domain.ports.audit_anchors import AuditAnchorStore
from aff.gateway.domain.ports.system import Clock
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from aff.gateway.domain.services.journal_state import mismatch, replay
from aff.shared.logging import get_logger

_log = get_logger(__name__)
STATE_BATCH = 200
MAX_MISMATCHES = 20
NOT_CONFIRMED = ChainVerification(valid=False, checked=0, confirmed=False)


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
        self._checkpoint: ChainHead | None = None
        self._full = asyncio.Lock()
        self._last_full: ChainVerification | None = None
        self._failed = False
        self._verified_at: datetime | None = None

    @property
    def verified_at(self) -> datetime | None:
        """Когда завершилась последняя полная проверка этого процесса."""
        return self._verified_at

    @property
    def failed(self) -> bool:
        """Последняя полная проверка сорвалась."""
        return self._failed

    async def start(self) -> None:
        if await self._anchors.latest() is not None:
            return
        async with self._uow(read_only=True) as uow:
            head = await uow.audit.head()
        if head is None:
            await self._append(self._chain.genesis_anchor(self._clock.now()))

    async def verify(self) -> ChainVerification:
        """Вся цепочка, якорь и сверка строк заявок и операций с журналом.

        Сверяются params, агент, эффект решения, решивший человек, ссылка цели, статусы и
        допустимость переходов. Остальное (снимки до и после, риск, причина, сеанс, сроки, данные
        компенсации) не сверяется: проверяется лишь, что оно читается.
        """
        # По очереди: итог по более раннему снимку иначе лёг бы поверх позднего.
        async with self._full:
            try:
                result = await self._verify(None, with_state=True)
            except Exception:
                self._failed = True
                raise
            self._failed = False
            self._last_full, self._verified_at = result, self._clock.now()
            self._advance(result)
            return result

    async def check(self) -> ChainVerification:
        """Только записи после последней проверенной; нарушение, найденное полной проверкой, и её
        срыв держатся до следующей успешной полной."""
        result = await self._verify(self._checkpoint, with_state=False)
        self._advance(result)
        if not result.valid:
            return result
        if self._last_full is not None and not self._last_full.valid:
            return self._last_full
        return NOT_CONFIRMED if self._failed else result

    async def status(self) -> ChainVerification:
        """`check` для опросов: сбой проверки — `NOT_CONFIRMED`, а не отказ всей сводки."""
        try:
            return await self.check()
        except Exception:
            _log.exception("audit_check_failed")
            return NOT_CONFIRMED

    def _advance(self, result: ChainVerification) -> None:
        head, current = result.head, self._checkpoint
        if result.valid and head is not None and (current is None or head.seq > current.seq):
            self._checkpoint = head

    async def _verify(self, after: ChainHead | None, *, with_state: bool) -> ChainVerification:
        # Якорь читается до снимка БД: якорь, записанный во время проверки, иначе указал бы
        # на запись, которой в снимке ещё нет. `_highest` — до файла: он растёт после записи.
        highest = self._highest
        anchor = await self._anchors.latest()
        async with self._uow(read_only=True) as uow:
            result = await uow.audit.verify(after)
            if not result.valid:
                return result
            mismatch = await self._mismatch(uow, anchor, highest)
            if mismatch is not None:
                return ChainVerification(
                    valid=False,
                    checked=result.checked,
                    broken_at=mismatch.broken_at,
                    anchor_mismatch=True,
                )
            if not with_state:
                return result
            checked, mismatches = await _compare_state(uow)
        return replace(
            result, valid=not mismatches, state_checked=checked, mismatches=tuple(mismatches)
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


async def _compare_state(uow: UnitOfWork) -> tuple[int, list[StateMismatch]]:
    found = [
        StateMismatch(intent_id, MismatchReason.MISSING)
        for intent_id in await uow.audit.missing_intents(MAX_MISMATCHES)
    ]
    checked = 0
    after: str | None = None
    while states := await uow.intents.stored_states(after, STATE_BATCH):
        trails: defaultdict[str | None, list[AuditEvent]] = defaultdict(list)
        for event in await uow.audit.trail([s.intent_id for s in states]):
            trails[event.intent_id].append(event)
        for state in states:
            reason = mismatch(state, replay(trails[state.intent_id]))
            if reason is not None and len(found) < MAX_MISMATCHES:
                found.append(StateMismatch(state.intent_id, reason))
        checked += len(states)
        after = states[-1].intent_id
    return checked, found
