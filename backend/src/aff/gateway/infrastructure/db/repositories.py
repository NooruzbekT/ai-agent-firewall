from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, RowMapping, Select, and_, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aff.gateway.domain.entities.audit_event import (
    AuditEvent,
    AuditRecord,
    ChainHead,
    ChainVerification,
)
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.ports.repositories import (
    AuditFilter,
    HumanDecision,
    IntentFilter,
    OperationFilter,
    Page,
)
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus, TokenStatus
from aff.gateway.infrastructure.db import mappers
from aff.gateway.infrastructure.db.models import (
    AuditRow,
    IntentRow,
    KeyValueRow,
    OperationRow,
    TokenRow,
)

VERIFY_BATCH = 1000
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# Диапазон INTEGER в SQLite: курсор больше переполнится при bind.
_MAX_SEQ = 2**63 - 1
MAX_PAGE = 200


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_PAGE))


async def _page[T](
    session: AsyncSession,
    stmt: Select[Any],
    limit: int,
    to_entity: Callable[[Any], T],
    cursor_of: Callable[[Any], str],
) -> Page[T]:
    size = _limit(limit)
    rows = (await session.execute(stmt.limit(size + 1))).mappings().all()
    items = tuple(to_entity(r) for r in rows[:size])
    next_cursor = cursor_of(rows[size - 1]) if len(rows) > size else None
    return Page(items, next_cursor)


class SqlIntentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, intent_id: str) -> Intent | None:
        row = (
            (
                await self._session.execute(
                    select(IntentRow.__table__).where(IntentRow.id == intent_id)
                )
            )
            .mappings()
            .first()
        )
        return mappers.intent_from_row(row) if row is not None else None

    async def get_for_update(self, intent_id: str) -> Intent | None:
        stmt = select(IntentRow.__table__).where(IntentRow.id == intent_id).with_for_update()
        row = (await self._session.execute(stmt)).mappings().first()
        return mappers.intent_from_row(row) if row is not None else None

    async def add(self, intent: Intent) -> None:
        await self._session.execute(insert(IntentRow), [mappers.intent_to_row(intent)])

    async def save(self, intent: Intent) -> None:
        values = mappers.intent_to_row(intent)
        del values["id"]
        await self._session.execute(
            update(IntentRow).where(IntentRow.id == intent.id).values(**values)
        )

    async def list(
        self, flt: IntentFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Intent]:
        conditions: list[ColumnElement[bool]] = []
        if flt.statuses:
            conditions.append(IntentRow.status.in_([str(s) for s in flt.statuses]))
        if flt.agent_id is not None:
            conditions.append(IntentRow.agent_id == flt.agent_id)
        if flt.action is not None:
            conditions.append(IntentRow.action == flt.action)
        if flt.expired_by is not None:
            conditions.append(IntentRow.expires_at <= flt.expired_by)
        if cursor is not None:
            conditions.append(IntentRow.id < cursor)
        stmt = select(IntentRow.__table__).where(*conditions).order_by(IntentRow.id.desc())
        return await _page(self._session, stmt, limit, mappers.intent_from_row, lambda r: r["id"])

    async def count_by_status(self) -> Mapping[IntentStatus, int]:
        stmt = select(IntentRow.status, func.count()).group_by(IntentRow.status)
        rows = (await self._session.execute(stmt)).all()
        return {IntentStatus(status): count for status, count in rows}

    async def human_decisions(self, since: datetime) -> Sequence[HumanDecision]:
        stmt = select(IntentRow.status, IntentRow.created_at, IntentRow.decided_at).where(
            IntentRow.decided_by.is_not(None), IntentRow.decided_at >= since
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            HumanDecision(status == str(IntentStatus.REJECTED), created, decided)
            for status, created, decided in rows
            if decided is not None
        ]

    async def count_pending(self, agent_id: str, now: datetime) -> int:
        withdrawn = and_(
            IntentRow.status == str(IntentStatus.CANCELLED),
            IntentRow.decided_by.is_(None),
            func.json_extract(IntentRow.decision_json, "$.effect") == str(Effect.REQUIRE_APPROVAL),
            IntentRow.expires_at > now,
        )
        stmt = (
            select(func.count())
            .select_from(IntentRow)
            .where(
                IntentRow.agent_id == agent_id,
                or_(IntentRow.status == str(IntentStatus.PENDING_APPROVAL), withdrawn),
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())


class SqlTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _one(self, condition: ColumnElement[bool]) -> IntentToken | None:
        row = (
            (await self._session.execute(select(TokenRow.__table__).where(condition)))
            .mappings()
            .first()
        )
        return mappers.token_from_row(row) if row is not None else None

    async def get(self, jti: str) -> IntentToken | None:
        return await self._one(TokenRow.jti == jti)

    async def get_by_intent(self, intent_id: str) -> IntentToken | None:
        return await self._one(TokenRow.intent_id == intent_id)

    async def add(self, token: IntentToken) -> None:
        await self._session.execute(insert(TokenRow), [mappers.token_to_row(token)])

    async def save(self, token: IntentToken) -> None:
        values = mappers.token_to_row(token)
        del values["jti"]
        await self._session.execute(
            update(TokenRow).where(TokenRow.jti == token.jti).values(**values)
        )

    async def consume(self, jti: str, at: datetime) -> bool:
        stmt = (
            update(TokenRow)
            .where(
                TokenRow.jti == jti,
                TokenRow.status == str(TokenStatus.ISSUED),
                TokenRow.expires_at > at,
            )
            .values(status=str(TokenStatus.USED), used_at=at)
        )
        result = await self._session.execute(stmt)
        return bool(getattr(result, "rowcount", 0) == 1)


class SqlOperationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _one(
        self, condition: ColumnElement[bool], *, for_update: bool = False
    ) -> Operation | None:
        stmt = select(OperationRow.__table__).where(condition)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.execute(stmt)).mappings().first()
        return mappers.operation_from_row(row) if row is not None else None

    async def get(self, operation_id: str) -> Operation | None:
        return await self._one(OperationRow.id == operation_id)

    async def get_for_update(self, operation_id: str) -> Operation | None:
        return await self._one(OperationRow.id == operation_id, for_update=True)

    async def get_by_intent(self, intent_id: str) -> Operation | None:
        return await self._one(OperationRow.intent_id == intent_id)

    async def add(self, operation: Operation) -> None:
        await self._session.execute(insert(OperationRow), [mappers.operation_to_row(operation)])

    async def save(self, operation: Operation) -> None:
        values = mappers.operation_to_row(operation)
        del values["id"]
        await self._session.execute(
            update(OperationRow).where(OperationRow.id == operation.id).values(**values)
        )

    async def list(
        self, flt: OperationFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Operation]:
        conditions: list[ColumnElement[bool]] = []
        if flt.statuses:
            conditions.append(OperationRow.status.in_([str(s) for s in flt.statuses]))
        if flt.intent_id is not None:
            conditions.append(OperationRow.intent_id == flt.intent_id)
        if flt.action is not None:
            conditions.append(OperationRow.action == flt.action)
        if flt.updated_before is not None:
            conditions.append(OperationRow.updated_at < flt.updated_before)
        if flt.updated_after is not None:
            conditions.append(OperationRow.updated_at >= flt.updated_after)
        if cursor is not None:
            conditions.append(
                OperationRow.id > cursor if flt.oldest_first else OperationRow.id < cursor
            )
        order = OperationRow.id.asc() if flt.oldest_first else OperationRow.id.desc()
        stmt = select(OperationRow.__table__).where(*conditions).order_by(order)
        return await _page(
            self._session, stmt, limit, mappers.operation_from_row, lambda r: r["id"]
        )

    async def count_by_status(self) -> Mapping[OperationStatus, int]:
        stmt = select(OperationRow.status, func.count()).group_by(OperationRow.status)
        rows = (await self._session.execute(stmt)).all()
        return {OperationStatus(status): count for status, count in rows}

    async def has_executed(self, action: ActionName, field: str, value: str) -> bool:
        if not _FIELD_RE.fullmatch(field):
            raise ValueError(f"invalid field name {field!r}")
        stmt = (
            select(OperationRow.id)
            .where(
                OperationRow.action == str(action),
                OperationRow.executed_at.is_not(None),
                func.json_extract(OperationRow.params_json, f"$.{field}") == value,
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).first() is not None


def _verify_rows(
    chain: AuditChain, rows: Sequence[RowMapping], after: ChainHead | None
) -> ChainVerification:
    """Строка, не отображаемая обратно в событие, — разрыв цепочки, а не ошибка сервера."""
    records: list[AuditRecord] = []
    unreadable: int | None = None
    for row in rows:
        try:
            records.append(mappers.audit_from_row(row))
        except (ValueError, TypeError, KeyError):
            unreadable = row["seq"]
            break
    result = chain.verify(records, after)
    if not result.valid or unreadable is None:
        return result
    return ChainVerification(valid=False, checked=result.checked + 1, broken_at=unreadable)


class SqlAuditRepository:
    def __init__(self, session: AsyncSession, chain: AuditChain) -> None:
        self._session = session
        self._chain = chain

    async def append(self, event: AuditEvent) -> AuditRecord:
        # Безопасно без явной блокировки: каждая транзакция начинается с BEGIN IMMEDIATE.
        last = await self.head()
        seq, prev_hash = (last[0] + 1, last[1]) if last is not None else (1, GENESIS_HASH)
        record = self._chain.seal(seq, event, prev_hash)
        await self._session.execute(insert(AuditRow), [mappers.audit_to_row(record)])
        return record

    @staticmethod
    def _conditions(flt: AuditFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if flt.events:
            conditions.append(AuditRow.event.in_([str(e) for e in flt.events]))
        if flt.intent_id is not None:
            conditions.append(AuditRow.intent_id == flt.intent_id)
        if flt.agent_id is not None:
            conditions.append(AuditRow.agent_id == flt.agent_id)
        return conditions

    async def count(self, flt: AuditFilter) -> int:
        stmt = select(func.count()).select_from(AuditRow).where(*self._conditions(flt))
        return int((await self._session.execute(stmt)).scalar_one())

    async def list(
        self, flt: AuditFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[AuditRecord]:
        conditions = self._conditions(flt)
        if cursor is not None:
            if not (cursor.isascii() and cursor.isdigit()) or int(cursor) > _MAX_SEQ:
                raise InvalidParamsError("Invalid cursor", {"cursor": cursor})
            conditions.append(AuditRow.seq < int(cursor))
        stmt = select(AuditRow.__table__).where(*conditions).order_by(AuditRow.seq.desc())
        return await _page(
            self._session, stmt, limit, mappers.audit_from_row, lambda r: str(r["seq"])
        )

    async def verify(self, after: ChainHead | None = None) -> ChainVerification:
        # Батчи хешируются в рабочем потоке: длинная цепочка не должна блокировать event loop.
        result = ChainVerification(valid=True, checked=after.checked if after else 0, head=after)
        while True:
            stmt = select(AuditRow.__table__).order_by(AuditRow.seq).limit(VERIFY_BATCH)
            if result.head is not None:
                stmt = stmt.where(AuditRow.seq > result.head.seq)
            rows = (await self._session.execute(stmt)).mappings().all()
            if not rows:
                return result
            result = await asyncio.to_thread(_verify_rows, self._chain, rows, result.head)
            if not result.valid or len(rows) < VERIFY_BATCH:
                return result

    async def head(self) -> tuple[int, str] | None:
        row = (
            await self._session.execute(
                select(AuditRow.seq, AuditRow.hash).order_by(AuditRow.seq.desc()).limit(1)
            )
        ).first()
        return (row[0], row[1]) if row is not None else None

    async def hash_at(self, seq: int) -> str | None:
        stmt = select(AuditRow.hash).where(AuditRow.seq == seq)
        return (await self._session.execute(stmt)).scalar_one_or_none()


class SqlKeyValueRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, key: str) -> str | None:
        row = (
            await self._session.execute(select(KeyValueRow.value).where(KeyValueRow.key == key))
        ).first()
        return row[0] if row is not None else None

    async def set(self, key: str, value: str) -> None:
        result = await self._session.execute(
            update(KeyValueRow).where(KeyValueRow.key == key).values(value=value)
        )
        if getattr(result, "rowcount", 0) == 0:
            await self._session.execute(insert(KeyValueRow), [{"key": key, "value": value}])
