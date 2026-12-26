from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, MetaData, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from aff.gateway.domain.entities.intent import DEFAULT_SESSION
from aff.gateway.infrastructure.db.column_types import UtcDateTime

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class IntentRow(Base):
    __tablename__ = "intents"
    __table_args__ = (
        Index("ix_intents_status_expires_at", "status", "expires_at"),
        Index("ix_intents_agent_id_status", "agent_id", "status"),
        Index("ix_intents_action_agent_id", "action", "agent_id"),
        Index("ix_intents_decided_at", "decided_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(128))
    params_json: Mapped[str] = mapped_column(Text)
    params_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    decision_json: Mapped[str] = mapped_column(Text)
    preview_json: Mapped[str] = mapped_column(Text)
    risk_json: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime())
    decided_by: Mapped[str | None] = mapped_column(String(128))
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    session: Mapped[str] = mapped_column(String(64), server_default=DEFAULT_SESSION)


class TokenRow(Base):
    __tablename__ = "tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    intent_id: Mapped[str] = mapped_column(ForeignKey("intents.id"), unique=True)
    params_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    issued_at: Mapped[datetime] = mapped_column(UtcDateTime())
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime())
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    revoked_reason: Mapped[str | None] = mapped_column(Text)


class OperationRow(Base):
    __tablename__ = "operations"
    __table_args__ = (
        Index("ix_operations_status_updated_at", "status", "updated_at"),
        Index("ix_operations_action", "action"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    intent_id: Mapped[str] = mapped_column(ForeignKey("intents.id"), unique=True)
    action: Mapped[str] = mapped_column(String(128))
    params_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    external_ref: Mapped[str | None] = mapped_column(String(256))
    result_json: Mapped[str] = mapped_column(Text)
    compensation_data_json: Mapped[str] = mapped_column(Text)
    compensation_result_json: Mapped[str | None] = mapped_column(Text)
    executed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    rolled_back_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime())
    reconcile_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    reconcile_next_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    reconcile_stopped_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    reconcile_blocked_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    reconcile_closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class AuditRow(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_event", "event"),
        Index("ix_audit_log_intent_id", "intent_id"),
        {"sqlite_autoincrement": True},
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(64), unique=True)
    ts: Mapped[datetime] = mapped_column(UtcDateTime())
    event: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(128))
    agent_id: Mapped[str | None] = mapped_column(String(128))
    intent_id: Mapped[str | None] = mapped_column(String(64))
    operation_id: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    data_json: Mapped[str] = mapped_column(Text)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class TelegramMessageRow(Base):
    __tablename__ = "telegram_messages"

    intent_id: Mapped[str] = mapped_column(ForeignKey("intents.id"), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    # Состояние заявки и операции, которое показывает карточка; пусто — её пора перерисовать.
    shown: Mapped[str] = mapped_column(String(96), server_default="")
    remind_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    reminder_id: Mapped[int | None] = mapped_column(BigInteger)


class TelegramAlertRow(Base):
    __tablename__ = "telegram_alerts"
    __table_args__ = (Index("ix_telegram_alerts_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    payload_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime())


class KeyValueRow(Base):
    __tablename__ = "kv"
    __table_args__ = (Index("ix_kv_expires_at", "expires_at"),)

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
