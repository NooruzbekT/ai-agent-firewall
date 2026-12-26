from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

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
from aff.gateway.domain.services.journal_state import StoredState
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus


@dataclass(frozen=True, slots=True)
class Page[T]:
    """`damaged` — курсоры строк этой страницы, которые не удалось разобрать."""

    items: tuple[T, ...]
    next_cursor: str | None = None
    damaged: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IntentFilter:
    statuses: tuple[IntentStatus, ...] = ()
    agent_id: str | None = None
    action: str | None = None
    expired_by: datetime | None = None  # expires_at <= expired_by, как в Token.is_expired_at


@dataclass(frozen=True, slots=True)
class OperationFilter:
    statuses: tuple[OperationStatus, ...] = ()
    intent_id: str | None = None
    action: str | None = None
    updated_before: datetime | None = None  # updated_at < updated_before
    updated_after: datetime | None = None  # updated_at >= updated_after
    reconcile_due: datetime | None = None  # Operation.reconcile_due(reconcile_due)
    reconcile_open: bool = False  # окно автоматической сверки ещё не закрыто
    oldest_first: bool = False  # по возрастанию id; курсор тогда — id > cursor


@dataclass(frozen=True, slots=True)
class AuditFilter:
    events: tuple[AuditEventType, ...] = ()
    intent_id: str | None = None
    agent_id: str | None = None


@dataclass(frozen=True, slots=True)
class HumanDecision:
    rejected: bool
    created_at: datetime
    decided_at: datetime


@dataclass(frozen=True, slots=True)
class SpendingFilter:
    """Заявки, занимающие лимит: исполненные, исполняемые, с неизвестным исходом, откатанные и
    одобренные с живым токеном. Время — момент разрешения (решение человека или preview)."""

    action: ActionName
    since: datetime  # момент разрешения > since
    now: datetime
    amount_field: str | None = None
    agent_id: str | None = None
    group: Mapping[str, str] = field(default_factory=dict)
    autonomous_only: bool = False  # без одобренных человеком
    exclude: str | None = None


class IntentRepository(Protocol):
    async def get(self, intent_id: str) -> Intent | None: ...
    async def get_for_update(self, intent_id: str) -> Intent | None: ...
    async def add(self, intent: Intent) -> None: ...
    async def save(self, intent: Intent) -> None: ...
    async def list(
        self, flt: IntentFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Intent]: ...
    async def count_by_status(self) -> Mapping[IntentStatus, int]: ...
    async def count_pending(
        self, agent_id: str, now: datetime, withdrawn_since: datetime | None = None
    ) -> int:
        """Ждущие человека и отозванные агентом до решения. Отозванная занимает место до своего
        `expires_at`, иначе цикл preview → cancel обходит лимит открытых заявок; созданные не
        позже `withdrawn_since` не считаются."""
        ...

    async def spent(self, flt: SpendingFilter) -> Decimal:
        """Сумма params[amount_field]; без него — число заявок."""
        ...

    async def stored_states(self, after: str | None, limit: int) -> Sequence[StoredState]:
        """Заявки с их операциями по возрастанию id, строго после `after`."""
        ...

    async def human_decisions(self, since: datetime) -> Sequence[HumanDecision]: ...


class TokenRepository(Protocol):
    async def get(self, jti: str) -> IntentToken | None: ...
    async def get_by_intent(self, intent_id: str) -> IntentToken | None: ...
    async def add(self, token: IntentToken) -> None: ...
    async def save(self, token: IntentToken) -> None: ...

    async def consume(self, jti: str, at: datetime) -> bool:
        """Атомарно issued -> used; False — токен уже не `issued` или истёк."""
        ...


class OperationRepository(Protocol):
    async def get(self, operation_id: str) -> Operation | None: ...
    async def get_for_update(self, operation_id: str) -> Operation | None: ...
    async def get_by_intent(self, intent_id: str) -> Operation | None: ...
    async def add(self, operation: Operation) -> None: ...
    async def save(self, operation: Operation) -> None: ...
    async def list(
        self, flt: OperationFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Operation]: ...
    async def count_by_status(self) -> Mapping[OperationStatus, int]: ...

    async def has_executed(self, action: ActionName, field: str, value: str) -> bool:
        """Исполнялась ли когда-либо операция `action` с params[field] == value."""
        ...


class AuditRepository(Protocol):
    """Только дополнение: методов update и delete нет намеренно."""

    async def append(self, event: AuditEvent) -> AuditRecord:
        """`seq` входит в хеш: задаётся явно (последний seq + 1) перед INSERT, под той же
        блокировкой записи, под которой читается предыдущий хеш."""
        ...

    async def list(
        self, flt: AuditFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[AuditRecord]: ...
    async def count(self, flt: AuditFilter) -> int: ...
    async def verify(self, after: ChainHead | None = None) -> ChainVerification:
        """Проверяет только записи после `after`, связывая первую с `after.hash`."""
        ...

    async def head(self) -> tuple[int, str] | None:
        """(seq, hash) последней записи; None — журнал пуст."""
        ...

    async def hash_at(self, seq: int) -> str | None: ...

    async def trail(self, intent_ids: Sequence[str]) -> Sequence[AuditEvent]:
        """События заявок, меняющие их состояние (`REPLAYED_EVENTS`), по возрастанию seq."""
        ...

    async def missing_intents(self, limit: int) -> Sequence[str]:
        """Заявки, создание которых есть в журнале, а строки нет."""
        ...

    async def count_by_event(self) -> Mapping[AuditEventType, int]: ...


class KeyValueRepository(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, expires_at: datetime | None = None) -> None:
        """`expires_at` — когда запись можно удалить; `get` срок не проверяет."""
        ...

    async def purge_expired(self, now: datetime) -> int: ...
