from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    RowMapping,
    Select,
    String,
    and_,
    case,
    delete,
    func,
    insert,
    or_,
    select,
    type_coerce,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from aff.gateway.domain.entities.audit_event import (
    AuditEvent,
    AuditEventType,
    AuditRecord,
    ChainHead,
    ChainVerification,
)
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.errors import InvalidParamsError, RecordDamagedError
from aff.gateway.domain.ports.repositories import (
    AuditFilter,
    HumanDecision,
    IntentFilter,
    OperationFilter,
    Page,
    SpendingFilter,
)
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from aff.gateway.domain.services.journal_state import REPLAYED_EVENTS, StoredState
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus, TokenStatus
from aff.gateway.infrastructure.db import mappers
from aff.gateway.infrastructure.db.column_types import UtcDateTime, parse_utc
from aff.gateway.infrastructure.db.jsoncodec import loads
from aff.gateway.infrastructure.db.models import (
    AuditRow,
    Base,
    IntentRow,
    KeyValueRow,
    OperationRow,
    TokenRow,
)
from aff.shared.logging import get_logger

_log = get_logger(__name__)
VERIFY_BATCH = 1000
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_SPENT_STATUSES = [
    str(s)
    for s in (
        IntentStatus.EXECUTING,
        IntentStatus.EXECUTED,
        IntentStatus.UNKNOWN,
        # Возврат не освобождает лимит: иначе цикл «перевод — откат» идёт без ограничений.
        IntentStatus.ROLLED_BACK,
    )
]
# Диапазон INTEGER в SQLite: курсор больше переполнится при bind.
_MAX_SEQ = 2**63 - 1
MAX_PAGE = 200


def _json_value(column: Any, name: str) -> ColumnElement[Any]:
    """NULL для испорченного JSON: `json_extract` прервал бы весь запрос."""
    return case((func.json_valid(column) == 1, func.json_extract(column, f"$.{name}")))


def _param_equals(column: Any, name: str, value: str) -> ColumnElement[bool]:
    if not _FIELD_RE.fullmatch(name):
        raise ValueError(f"invalid field name {name!r}")
    equals: ColumnElement[bool] = _json_value(column, name) == value
    return equals


def stored_rows(model: type[Base]) -> Select[Any]:
    """Строки таблицы для `mappers`: даты — хранимым текстом."""
    return select(
        *(
            type_coerce(c, String).label(c.name) if isinstance(c.type, UtcDateTime) else c
            for c in model.__table__.columns
        )
    )


def _intent_rows() -> Select[Any]:
    reason = select(TokenRow.revoked_reason).where(TokenRow.intent_id == IntentRow.id)
    return stored_rows(IntentRow).add_columns(reason.scalar_subquery().label("revoked_reason"))


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_PAGE))


def _entity[T](to_entity: Callable[[Any], T], row: RowMapping, record: str, key: str = "id") -> T:
    try:
        return to_entity(row)
    except Exception as exc:
        details = {"record": record, key: str(row[key])}
        _log.warning("row_unreadable", **details, error=type(exc).__name__)
        raise RecordDamagedError(details=details) from exc


async def _page[T](
    session: AsyncSession,
    stmt: Select[Any],
    limit: int,
    to_entity: Callable[[Any], T],
    cursor_of: Callable[[Any], str],
) -> Page[T]:
    size = _limit(limit)
    rows = (await session.execute(stmt.limit(size + 1))).mappings().all()
    items: list[T] = []
    damaged: list[str] = []
    for row in rows[:size]:
        try:
            items.append(to_entity(row))
        except Exception as exc:
            damaged.append(cursor_of(row))
            _log.warning("row_unreadable", row=damaged[-1], error=type(exc).__name__)
    next_cursor = cursor_of(rows[size - 1]) if len(rows) > size else None
    return Page(tuple(items), next_cursor, tuple(damaged))


def _known[E: StrEnum](kind: type[E], rows: Iterable[tuple[Any, int]]) -> Mapping[E, int]:
    """Незнакомое значение, вписанное в базу в обход шлюза, показывает проверка журнала."""
    return {kind(value): count for value, count in rows if value in kind}


class SqlIntentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, intent_id: str) -> Intent | None:
        stmt = _intent_rows().where(IntentRow.id == intent_id)
        row = (await self._session.execute(stmt)).mappings().first()
        return _entity(mappers.intent_from_row, row, "intent") if row is not None else None

    async def get_for_update(self, intent_id: str) -> Intent | None:
        stmt = _intent_rows().where(IntentRow.id == intent_id).with_for_update()
        row = (await self._session.execute(stmt)).mappings().first()
        return _entity(mappers.intent_from_row, row, "intent") if row is not None else None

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
        stmt = _intent_rows().where(*conditions).order_by(IntentRow.id.desc())
        return await _page(self._session, stmt, limit, mappers.intent_from_row, lambda r: r["id"])

    async def count_by_status(self) -> Mapping[IntentStatus, int]:
        stmt = select(IntentRow.status, func.count()).group_by(IntentRow.status)
        rows = (await self._session.execute(stmt)).all()
        return _known(IntentStatus, rows)

    async def stored_states(self, after: str | None, limit: int) -> Sequence[StoredState]:
        stmt = _intent_rows().order_by(IntentRow.id).limit(limit)
        if after is not None:
            stmt = stmt.where(IntentRow.id > after)
        rows = (await self._session.execute(stmt)).mappings().all()
        ids = [r["id"] for r in rows]
        operations = await self._by_intent(OperationRow, ids)
        tokens = await self._by_intent(TokenRow, ids)
        return await asyncio.to_thread(
            lambda: [
                mappers.stored_state_from_rows(r, operations.get(r["id"]), tokens.get(r["id"]))
                for r in rows
            ]
        )

    async def _by_intent(
        self, model: type[OperationRow | TokenRow], ids: Sequence[str]
    ) -> dict[str, RowMapping]:
        stmt = stored_rows(model).where(model.intent_id.in_(ids))
        rows = (await self._session.execute(stmt)).mappings().all()
        return {row["intent_id"]: row for row in rows}

    async def human_decisions(self, since: datetime) -> Sequence[HumanDecision]:
        stmt = select(
            IntentRow.status,
            type_coerce(IntentRow.created_at, String),
            type_coerce(IntentRow.decided_at, String),
        ).where(IntentRow.decided_by.is_not(None), IntentRow.decided_at >= since)
        decisions = []
        for status, created, decided in (await self._session.execute(stmt)).all():
            # Строка с нечитаемой датой видна в проверке журнала; сводка без неё нужнее отказа.
            with suppress(ValueError, TypeError):
                rejected = status == str(IntentStatus.REJECTED)
                decisions.append(HumanDecision(rejected, parse_utc(created), parse_utc(decided)))
        return decisions

    async def spent(self, flt: SpendingFilter) -> Decimal:
        conditions: list[ColumnElement[bool]] = [
            IntentRow.action == str(flt.action),
            or_(
                IntentRow.status.in_(_SPENT_STATUSES),
                and_(
                    IntentRow.status == str(IntentStatus.APPROVED), IntentRow.expires_at > flt.now
                ),
            ),
            func.coalesce(IntentRow.decided_at, IntentRow.created_at) > flt.since,
            *(_param_equals(IntentRow.params_json, k, v) for k, v in flt.group.items()),
        ]
        if flt.agent_id is not None:
            conditions.append(IntentRow.agent_id == flt.agent_id)
        if flt.autonomous_only:
            conditions.append(IntentRow.decided_by.is_(None))
        if flt.exclude is not None:
            conditions.append(IntentRow.id != flt.exclude)
        rows = (await self._session.execute(select(IntentRow.params_json).where(*conditions))).all()
        if flt.amount_field is None:
            return Decimal(len(rows))
        # Не SUM в SQL: SQLite складывает дробные числа как float.
        return sum((_amount(row[0], flt.amount_field) for row in rows), Decimal(0))

    async def count_pending(
        self, agent_id: str, now: datetime, withdrawn_since: datetime | None = None
    ) -> int:
        withdrawn = and_(
            IntentRow.status == str(IntentStatus.CANCELLED),
            IntentRow.decided_by.is_(None),
            _json_value(IntentRow.decision_json, "effect") == str(Effect.REQUIRE_APPROVAL),
            IntentRow.expires_at > now,
            *([] if withdrawn_since is None else [IntentRow.created_at > withdrawn_since]),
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


def _amount(params_json: str, name: str) -> Decimal:
    """Нечитаемая сумма — ноль: одна испорченная строка не закрывает действие всем агентам."""
    try:
        params = loads(params_json)
    except Exception:
        return Decimal(0)
    value = params.get(name) if isinstance(params, Mapping) else None
    return Decimal(value) if isinstance(value, int | Decimal) else Decimal(0)


class SqlTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _one(self, condition: ColumnElement[bool]) -> IntentToken | None:
        row = (
            (await self._session.execute(stored_rows(TokenRow).where(condition))).mappings().first()
        )
        if row is None:
            return None
        return _entity(mappers.token_from_row, row, "token", key="intent_id")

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
        stmt = stored_rows(OperationRow).where(condition)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.execute(stmt)).mappings().first()
        return _entity(mappers.operation_from_row, row, "operation") if row is not None else None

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
        if flt.reconcile_due is not None:
            conditions += [
                OperationRow.status == str(OperationStatus.UNKNOWN),
                OperationRow.reconcile_stopped_at.is_(None),
                OperationRow.reconcile_closed_at.is_(None),
                or_(
                    OperationRow.reconcile_next_at.is_(None),
                    OperationRow.reconcile_next_at <= flt.reconcile_due,
                ),
            ]
        if flt.reconcile_open:
            conditions.append(OperationRow.reconcile_closed_at.is_(None))
        if cursor is not None:
            conditions.append(
                OperationRow.id > cursor if flt.oldest_first else OperationRow.id < cursor
            )
        order = OperationRow.id.asc() if flt.oldest_first else OperationRow.id.desc()
        stmt = stored_rows(OperationRow).where(*conditions).order_by(order)
        return await _page(
            self._session, stmt, limit, mappers.operation_from_row, lambda r: r["id"]
        )

    async def count_by_status(self) -> Mapping[OperationStatus, int]:
        stmt = select(OperationRow.status, func.count()).group_by(OperationRow.status)
        rows = (await self._session.execute(stmt)).all()
        return _known(OperationStatus, rows)

    async def has_executed(self, action: ActionName, field: str, value: str) -> bool:
        stmt = (
            select(OperationRow.id)
            .where(
                OperationRow.action == str(action),
                OperationRow.executed_at.is_not(None),
                _param_equals(OperationRow.params_json, field, value),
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
        except Exception:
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
        # Безопасно без явной блокировки: пишущая транзакция начинается с BEGIN IMMEDIATE.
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
        stmt = stored_rows(AuditRow).where(*conditions).order_by(AuditRow.seq.desc())
        return await _page(
            self._session, stmt, limit, mappers.audit_from_row, lambda r: str(r["seq"])
        )

    async def verify(self, after: ChainHead | None = None) -> ChainVerification:
        # Батчи хешируются в рабочем потоке: длинная цепочка не должна блокировать event loop.
        result = ChainVerification(valid=True, checked=after.checked if after else 0, head=after)
        while True:
            stmt = stored_rows(AuditRow).order_by(AuditRow.seq).limit(VERIFY_BATCH)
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

    async def trail(self, intent_ids: Sequence[str]) -> Sequence[AuditEvent]:
        stmt = (
            stored_rows(AuditRow)
            .where(
                AuditRow.intent_id.in_(intent_ids),
                AuditRow.event.in_([str(e) for e in REPLAYED_EVENTS]),
            )
            .order_by(AuditRow.seq)
        )
        rows = (await self._session.execute(stmt)).mappings().all()
        return [_entity(mappers.audit_from_row, row, "audit", key="seq").event for row in rows]

    async def missing_intents(self, limit: int) -> Sequence[str]:
        stmt = (
            select(AuditRow.intent_id)
            .where(
                AuditRow.event == str(AuditEventType.POLICY_EVALUATED),
                AuditRow.intent_id.not_in(select(IntentRow.id)),
            )
            .order_by(AuditRow.seq)
            .limit(limit)
        )
        return [str(i) for i in (await self._session.execute(stmt)).scalars()]

    async def count_by_event(self) -> Mapping[AuditEventType, int]:
        stmt = select(AuditRow.event, func.count()).group_by(AuditRow.event)
        rows = (await self._session.execute(stmt)).all()
        return _known(AuditEventType, rows)


class SqlKeyValueRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, key: str) -> str | None:
        row = (
            await self._session.execute(select(KeyValueRow.value).where(KeyValueRow.key == key))
        ).first()
        return row[0] if row is not None else None

    async def set(self, key: str, value: str, expires_at: datetime | None = None) -> None:
        values = {"value": value, "expires_at": expires_at}
        result = await self._session.execute(
            update(KeyValueRow).where(KeyValueRow.key == key).values(**values)
        )
        if getattr(result, "rowcount", 0) == 0:
            await self._session.execute(insert(KeyValueRow), [{"key": key, **values}])

    async def purge_expired(self, now: datetime) -> int:
        result = await self._session.execute(
            delete(KeyValueRow).where(KeyValueRow.expires_at <= now)
        )
        return int(getattr(result, "rowcount", 0))
