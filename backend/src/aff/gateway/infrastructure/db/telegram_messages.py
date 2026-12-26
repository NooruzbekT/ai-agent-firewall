from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Row,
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
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.dml import UpdateBase

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.errors import RecordDamagedError
from aff.gateway.domain.value_objects.enums import IntentStatus
from aff.gateway.infrastructure.db import mappers
from aff.gateway.infrastructure.db.column_types import parse_utc
from aff.gateway.infrastructure.db.models import (
    IntentRow,
    OperationRow,
    TelegramAlertRow,
    TelegramMessageRow,
    TokenRow,
)
from aff.gateway.infrastructure.db.repositories import stored_rows
from aff.gateway.infrastructure.db.session import session_factory
from aff.shared.logging import get_logger

_log = get_logger(__name__)
BATCH = 50
KEEP_ALERTS = timedelta(days=30)

M, A = TelegramMessageRow, TelegramAlertRow


class AlertStatus(StrEnum):
    WAITING = "waiting"
    DELIVERED = "delivered"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class CardKey:
    intent_id: str
    chat_id: int


@dataclass(frozen=True, slots=True)
class CardState:
    """`revision` меняется с каждой переменой, которую видно в карточке."""

    intent: Intent
    operation: Operation | None
    revision: str


@dataclass(frozen=True, slots=True)
class SentCard:
    message_id: int
    shown: str
    remind_at: datetime | None = None
    reminder_id: int | None = None


@dataclass(frozen=True, slots=True)
class StoredAlert:
    id: int
    chat_id: int
    kind: str
    payload: Mapping[str, Any]
    created_at: datetime


# Склейка в SQL, а не в Python: по ней же ищутся отставшие карточки.
_REVISION = (
    IntentRow.status
    + "|"
    + func.coalesce(OperationRow.status, "")
    + "|"
    + type_coerce(IntentRow.updated_at, String)
    # Остановка сверки не меняет ни статусов, ни `updated_at`.
    + case(
        (
            func.coalesce(
                OperationRow.reconcile_stopped_at,
                OperationRow.reconcile_blocked_at,
                OperationRow.reconcile_closed_at,
            ).is_not(None),
            "|stopped",
        ),
        else_="",
    )
)


class SqlTelegramMessages:
    """Какая карточка в каком чате что показывает и какие тревоги ещё не доставлены.
    Намеренно вне домена: это состояние доставки, а не заявки."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._sessions = session_factory(engine)
        self._read_sessions = session_factory(engine, read_only=True)

    async def due_cards(self, chats: Collection[int], now: datetime) -> list[CardKey]:
        """Ждущие заявки без карточки в чате и карточки, отставшие от заявки или операции."""
        waiting = and_(
            IntentRow.status == str(IntentStatus.PENDING_APPROVAL), IntentRow.expires_at > now
        )
        found: list[CardKey] = []
        for chat_id in sorted(chats):
            here = and_(M.intent_id == IntentRow.id, M.chat_id == chat_id)
            missing = (
                select(IntentRow.id)
                .outerjoin(M, here)
                .where(waiting, M.message_id.is_(None))
                .order_by(IntentRow.id)
            )
            outdated = (
                select(IntentRow.id)
                .join(M, here)
                .outerjoin(OperationRow, OperationRow.intent_id == IntentRow.id)
                .where(M.shown != _REVISION)
                .order_by(IntentRow.id)
            )
            for stmt in (missing, outdated):
                rows = await self._all(stmt.limit(BATCH))
                found += [CardKey(row[0], chat_id) for row in rows]
        return found

    async def state(self, intent_id: str) -> CardState | None:
        """RecordDamagedError — строка заявки или операции не читается."""
        async with self._read_sessions() as session:
            stmt = (
                stored_rows(IntentRow)
                .add_columns(_REVISION.label("revision"), TokenRow.revoked_reason)
                .outerjoin(OperationRow, OperationRow.intent_id == IntentRow.id)
                .outerjoin(TokenRow, TokenRow.intent_id == IntentRow.id)
                .where(IntentRow.id == intent_id)
            )
            intent = (await session.execute(stmt)).mappings().first()
            if intent is None:
                return None
            stmt = stored_rows(OperationRow).where(OperationRow.intent_id == intent_id)
            operation = (await session.execute(stmt)).mappings().first()
        try:
            return CardState(
                mappers.intent_from_row(intent),
                mappers.operation_from_row(operation) if operation is not None else None,
                intent["revision"],
            )
        except Exception as exc:
            raise RecordDamagedError(details={"intent_id": intent_id}) from exc

    async def sent(self, key: CardKey) -> SentCard | None:
        rows = await self._all(
            select(M.message_id, M.shown, M.remind_at, M.reminder_id).where(_at(key))
        )
        return SentCard(*rows[0]) if rows else None

    async def save(self, key: CardKey, card: SentCard) -> None:
        values = {
            "message_id": card.message_id,
            "shown": card.shown,
            "remind_at": card.remind_at,
            "reminder_id": card.reminder_id,
        }
        await self._write(
            delete(M).where(_at(key)),
            insert(M).values(intent_id=key.intent_id, chat_id=key.chat_id, **values),
        )

    async def forget(self, key: CardKey) -> None:
        await self._write(delete(M).where(_at(key)))

    async def due_reminders(self, chats: Collection[int], now: datetime) -> list[CardKey]:
        stmt = (
            select(M.intent_id, M.chat_id)
            .join(IntentRow, IntentRow.id == M.intent_id)
            .where(
                M.chat_id.in_(chats),
                M.remind_at <= now,
                IntentRow.status == str(IntentStatus.PENDING_APPROVAL),
                IntentRow.expires_at > now,
            )
            .limit(BATCH)
        )
        return [CardKey(*row) for row in await self._all(stmt)]

    async def add_alerts(
        self, chats: Collection[int], kind: str, payload: Mapping[str, object], at: datetime
    ) -> None:
        text = json.dumps(payload, ensure_ascii=False, default=str)
        rows = [
            {
                "chat_id": chat_id,
                "kind": kind,
                "payload_json": text,
                "status": str(AlertStatus.WAITING),
                "created_at": at,
            }
            for chat_id in sorted(chats)
        ]
        if rows:
            await self._write(
                delete(A).where(
                    A.status != str(AlertStatus.WAITING), A.created_at < at - KEEP_ALERTS
                ),
                insert(A).values(rows),
            )

    async def waiting_alerts(self, chats: Collection[int]) -> list[StoredAlert]:
        """Нечитаемая строка помечается недоставленной: иначе она держала бы все остальные."""
        stmt = (
            select(A.id, A.chat_id, A.kind, A.payload_json, type_coerce(A.created_at, String))
            .where(A.status == str(AlertStatus.WAITING), A.chat_id.in_(chats))
            .order_by(A.id)
            .limit(BATCH)
        )
        found: list[StoredAlert] = []
        for alert_id, chat_id, kind, payload, created_at in await self._all(stmt):
            try:
                alert = StoredAlert(
                    alert_id, chat_id, kind, json.loads(payload), parse_utc(created_at)
                )
            except Exception as exc:
                _log.error("telegram_alert_unreadable", id=alert_id, error=type(exc).__name__)
                await self.finish_alert(alert_id, AlertStatus.FAILED)
            else:
                found.append(alert)
        return found

    async def finish_alert(self, alert_id: int, status: AlertStatus) -> None:
        await self._write(update(A).where(A.id == alert_id).values(status=str(status)))

    async def counts(self, chats: Collection[int], now: datetime) -> dict[str, int]:
        """Карточки и тревоги вместе; `failed` — тревоги, от доставки которых отказались.
        Чат удалённого администратора ничего не ждёт."""
        stmt = (
            select(A.status, func.count())
            .where(or_(A.status != str(AlertStatus.WAITING), A.chat_id.in_(chats)))
            .group_by(A.status)
        )
        alerts = {row[0]: row[1] for row in await self._all(stmt)}
        cards = (await self._all(select(func.count()).select_from(M)))[0][0]
        due = len(await self.due_cards(chats, now))
        return {
            "waiting": alerts.get(AlertStatus.WAITING, 0) + due,
            "delivered": alerts.get(AlertStatus.DELIVERED, 0) + cards,
            "failed": alerts.get(AlertStatus.FAILED, 0),
        }

    async def _all(self, stmt: Select[*tuple[Any, ...]]) -> Sequence[Row[*tuple[Any, ...]]]:
        async with self._read_sessions() as session:
            return (await session.execute(stmt)).all()

    async def _write(self, *statements: UpdateBase) -> None:
        async with self._sessions() as session:
            for statement in statements:
                await session.execute(statement)
            await session.commit()


def _at(key: CardKey) -> ColumnElement[bool]:
    return and_(M.intent_id == key.intent_id, M.chat_id == key.chat_id)
