from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from types import TracebackType
from typing import Self

from aff.gateway.domain.entities.audit_event import (
    AuditAnchor,
    AuditEvent,
    AuditEventType,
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
    AuditRepository,
    HumanDecision,
    IntentFilter,
    IntentRepository,
    KeyValueRepository,
    OperationFilter,
    OperationRepository,
    Page,
    SpendingFilter,
    TokenRepository,
)
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from aff.gateway.domain.services.journal_state import REPLAYED_EVENTS, StoredState
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus, TokenStatus
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from tests.fakes.system import DEFAULT_NOW


@dataclass
class Store:
    intents: dict[str, Intent] = field(default_factory=dict)
    tokens: dict[str, IntentToken] = field(default_factory=dict)
    operations: dict[str, Operation] = field(default_factory=dict)
    audit: list[AuditRecord] = field(default_factory=list)
    kv: dict[str, str] = field(default_factory=dict)
    kv_expires: dict[str, datetime] = field(default_factory=dict)


class _Intents:
    def __init__(self, store: Store) -> None:
        self._s = store

    async def get(self, intent_id: str) -> Intent | None:
        return copy.deepcopy(self._s.intents.get(intent_id))

    async def get_for_update(self, intent_id: str) -> Intent | None:
        return await self.get(intent_id)

    async def add(self, intent: Intent) -> None:
        if intent.id in self._s.intents:
            raise ValueError(f"duplicate intent {intent.id}")
        self._s.intents[intent.id] = copy.deepcopy(intent)

    async def save(self, intent: Intent) -> None:
        self._s.intents[intent.id] = copy.deepcopy(intent)

    async def list(
        self, flt: IntentFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Intent]:
        items = [
            copy.deepcopy(i)
            for i in sorted(self._s.intents.values(), key=lambda i: i.id, reverse=True)
            if (not flt.statuses or i.status in flt.statuses)
            and (flt.agent_id is None or i.agent_id == flt.agent_id)
            and (flt.action is None or str(i.action) == flt.action)
            and (
                flt.expired_by is None
                or (i.expires_at is not None and i.expires_at <= flt.expired_by)
            )
            and (cursor is None or i.id < cursor)
        ]
        return Page(tuple(items[:limit]), None)

    async def count_by_status(self) -> Mapping[IntentStatus, int]:
        return Counter(i.status for i in self._s.intents.values())

    async def stored_states(self, after: str | None, limit: int) -> Sequence[StoredState]:
        operations = {o.intent_id: o for o in self._s.operations.values()}
        states = []
        for i in sorted(self._s.intents.values(), key=lambda i: i.id):
            if after is not None and i.id <= after:
                continue
            o = operations.get(i.id)
            states.append(
                StoredState(
                    intent_id=i.id,
                    agent_id=i.agent_id,
                    status=str(i.status),
                    params_hash=str(i.params_hash),
                    actual_hash=str(ParamsFingerprint.of(i.action, i.params)),
                    effect=str(i.decision.effect),
                    decided_by=i.decided_by,
                    operation_id=o.id if o else None,
                    operation_status=str(o.status) if o else None,
                    operation_hash=str(ParamsFingerprint.of(o.action, o.params)) if o else None,
                    external_ref=o.external_ref if o else None,
                )
            )
        return states[:limit]

    async def human_decisions(self, since: datetime) -> Sequence[HumanDecision]:
        return [
            HumanDecision(i.status is IntentStatus.REJECTED, i.created_at, i.decided_at)
            for i in self._s.intents.values()
            if i.decided_by is not None and i.decided_at is not None and i.decided_at >= since
        ]

    async def spent(self, flt: SpendingFilter) -> Decimal:
        found = [
            i
            for i in self._s.intents.values()
            if i.action == flt.action
            and (
                i.status
                in {
                    IntentStatus.EXECUTING,
                    IntentStatus.EXECUTED,
                    IntentStatus.UNKNOWN,
                    IntentStatus.ROLLED_BACK,
                }
                or (
                    i.status is IntentStatus.APPROVED
                    and i.expires_at is not None
                    and i.expires_at > flt.now
                )
            )
            and (i.decided_at or i.created_at) > flt.since
            and (flt.agent_id is None or i.agent_id == flt.agent_id)
            and all(i.params.get(k) == v for k, v in flt.group.items())
            and not (flt.autonomous_only and i.decided_by is not None)
            and i.id != flt.exclude
        ]
        if flt.amount_field is None:
            return Decimal(len(found))
        amounts = [i.params.get(flt.amount_field) for i in found]
        return sum((Decimal(a) for a in amounts if isinstance(a, int | Decimal)), Decimal(0))

    async def count_pending(
        self, agent_id: str, now: datetime, withdrawn_since: datetime | None = None
    ) -> int:
        return sum(
            i.agent_id == agent_id
            and (
                i.status is IntentStatus.PENDING_APPROVAL
                or (
                    i.status is IntentStatus.CANCELLED
                    and i.decided_by is None
                    and i.decision.effect is Effect.REQUIRE_APPROVAL
                    and i.expires_at is not None
                    and i.expires_at > now
                    and (withdrawn_since is None or i.created_at > withdrawn_since)
                )
            )
            for i in self._s.intents.values()
        )


class _Tokens:
    def __init__(self, store: Store) -> None:
        self._s = store

    async def get(self, jti: str) -> IntentToken | None:
        return copy.deepcopy(self._s.tokens.get(jti))

    async def get_by_intent(self, intent_id: str) -> IntentToken | None:
        found = next((t for t in self._s.tokens.values() if t.intent_id == intent_id), None)
        return copy.deepcopy(found)

    async def add(self, token: IntentToken) -> None:
        if token.intent_id not in self._s.intents:
            raise ValueError("token references a missing intent")
        if any(t.intent_id == token.intent_id for t in self._s.tokens.values()):
            raise ValueError("one token per intent")
        self._s.tokens[token.jti] = copy.deepcopy(token)

    async def save(self, token: IntentToken) -> None:
        self._s.tokens[token.jti] = copy.deepcopy(token)

    async def consume(self, jti: str, at: datetime) -> bool:
        token = self._s.tokens.get(jti)
        if token is None or token.status is not TokenStatus.ISSUED or token.expires_at <= at:
            return False
        token.status = TokenStatus.USED
        token.used_at = at
        return True


class _Operations:
    def __init__(self, store: Store) -> None:
        self._s = store

    async def get(self, operation_id: str) -> Operation | None:
        return copy.deepcopy(self._s.operations.get(operation_id))

    async def get_for_update(self, operation_id: str) -> Operation | None:
        return await self.get(operation_id)

    async def get_by_intent(self, intent_id: str) -> Operation | None:
        found = next((o for o in self._s.operations.values() if o.intent_id == intent_id), None)
        return copy.deepcopy(found)

    async def add(self, operation: Operation) -> None:
        if operation.intent_id not in self._s.intents:
            raise ValueError("operation references a missing intent")
        if any(o.intent_id == operation.intent_id for o in self._s.operations.values()):
            raise ValueError("one operation per intent")
        self._s.operations[operation.id] = copy.deepcopy(operation)

    async def save(self, operation: Operation) -> None:
        self._s.operations[operation.id] = copy.deepcopy(operation)

    async def list(
        self, flt: OperationFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[Operation]:
        items = [
            copy.deepcopy(o)
            for o in sorted(
                self._s.operations.values(), key=lambda o: o.id, reverse=not flt.oldest_first
            )
            if (not flt.statuses or o.status in flt.statuses)
            and (flt.intent_id is None or o.intent_id == flt.intent_id)
            and (flt.action is None or str(o.action) == flt.action)
            and (flt.updated_before is None or o.updated_at < flt.updated_before)
            and (flt.updated_after is None or o.updated_at >= flt.updated_after)
            and (flt.reconcile_due is None or o.reconcile_due(flt.reconcile_due))
            and (not flt.reconcile_open or o.reconcile.closed_at is None)
            and (cursor is None or (o.id > cursor if flt.oldest_first else o.id < cursor))
        ]
        page = tuple(items[:limit])
        return Page(page, page[-1].id if len(items) > limit else None)

    async def count_by_status(self) -> Mapping[OperationStatus, int]:
        return Counter(o.status for o in self._s.operations.values())

    async def has_executed(self, action: ActionName, field: str, value: str) -> bool:
        return any(
            o.action == action and o.executed_at is not None and o.params.get(field) == value
            for o in self._s.operations.values()
        )


TEST_AUDIT_CHAIN = AuditChain("test-audit-secret")


class _Audit:
    def __init__(self, store: Store) -> None:
        self._s = store

    async def append(self, event: AuditEvent) -> AuditRecord:
        last = self._s.audit[-1] if self._s.audit else None
        record = TEST_AUDIT_CHAIN.seal(
            last.seq + 1 if last else 1, event, last.hash if last else GENESIS_HASH
        )
        self._s.audit.append(record)
        return record

    @staticmethod
    def _matches(r: AuditRecord, flt: AuditFilter) -> bool:
        return (
            (not flt.events or r.event.event in flt.events)
            and (flt.intent_id is None or r.event.intent_id == flt.intent_id)
            and (flt.agent_id is None or r.event.agent_id == flt.agent_id)
        )

    async def list(
        self, flt: AuditFilter, cursor: str | None = None, limit: int = 50
    ) -> Page[AuditRecord]:
        if cursor is not None and not (cursor.isascii() and cursor.isdigit()):
            raise InvalidParamsError("Invalid cursor", {"cursor": cursor})
        items = [
            r
            for r in reversed(self._s.audit)
            if self._matches(r, flt) and (cursor is None or r.seq < int(cursor))
        ]
        return Page(tuple(items[:limit]), None)

    async def count(self, flt: AuditFilter) -> int:
        return sum(self._matches(r, flt) for r in self._s.audit)

    async def verify(self, after: ChainHead | None = None) -> ChainVerification:
        start = after.seq if after else 0
        return TEST_AUDIT_CHAIN.verify([r for r in self._s.audit if r.seq > start], after)

    async def head(self) -> tuple[int, str] | None:
        last = self._s.audit[-1] if self._s.audit else None
        return (last.seq, last.hash) if last else None

    async def hash_at(self, seq: int) -> str | None:
        return next((r.hash for r in self._s.audit if r.seq == seq), None)

    async def trail(self, intent_ids: Sequence[str]) -> Sequence[AuditEvent]:
        return [
            r.event
            for r in self._s.audit
            if r.event.intent_id in intent_ids and r.event.event in REPLAYED_EVENTS
        ]

    async def missing_intents(self, limit: int) -> Sequence[str]:
        missing = [
            r.event.intent_id
            for r in self._s.audit
            if r.event.event is AuditEventType.POLICY_EVALUATED
            and r.event.intent_id is not None
            and r.event.intent_id not in self._s.intents
        ]
        return missing[:limit]

    async def count_by_event(self) -> Mapping[AuditEventType, int]:
        return Counter(r.event.event for r in self._s.audit)


class _KeyValue:
    def __init__(self, store: Store) -> None:
        self._s = store

    async def get(self, key: str) -> str | None:
        return self._s.kv.get(key)

    async def set(self, key: str, value: str, expires_at: datetime | None = None) -> None:
        self._s.kv[key] = value
        self._s.kv_expires.pop(key, None)
        if expires_at is not None:
            self._s.kv_expires[key] = expires_at

    async def purge_expired(self, now: datetime) -> int:
        expired = [key for key, at in self._s.kv_expires.items() if at <= now]
        for key in expired:
            del self._s.kv[key], self._s.kv_expires[key]
        return len(expired)


class InMemoryUnitOfWork:
    """Работает с копией хранилища; commit() публикует копию, иначе она отбрасывается."""

    intents: IntentRepository
    tokens: TokenRepository
    operations: OperationRepository
    audit: AuditRepository
    kv: KeyValueRepository

    def __init__(self, owner: InMemoryUnitOfWorkFactory, *, read_only: bool = False) -> None:
        self._owner = owner
        self._read_only = read_only
        self._work: Store | None = None

    def _bind(self, work: Store) -> None:
        self._work = work
        self.intents = _Intents(work)
        self.tokens = _Tokens(work)
        self.operations = _Operations(work)
        self.audit = _Audit(work)
        self.kv = _KeyValue(work)

    async def __aenter__(self) -> Self:
        self._bind(copy.deepcopy(self._owner.store))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._work = None

    async def commit(self) -> None:
        if self._work is None:
            raise RuntimeError("unit of work is not active")
        if self._read_only:
            raise RuntimeError("read-only unit of work cannot commit")
        if self._owner.failing_commits:
            self._owner.failing_commits -= 1
            raise RuntimeError("database is locked")
        self._owner.store = copy.deepcopy(self._work)
        self._owner.commits += 1

    async def rollback(self) -> None:
        self._bind(copy.deepcopy(self._owner.store))


class InMemoryUnitOfWorkFactory:
    def __init__(self) -> None:
        self.store = Store()
        self.commits = 0
        self.failing_commits = 0
        self.write_opens = 0

    def __call__(self, *, read_only: bool = False) -> InMemoryUnitOfWork:
        if not read_only:
            self.write_opens += 1
        return InMemoryUnitOfWork(self, read_only=read_only)

    def events(self) -> list[str]:
        return [str(r.event.event) for r in self.store.audit]


class InMemoryAnchorStore:
    def __init__(self, *anchors: AuditAnchor) -> None:
        self.anchors: list[AuditAnchor] = list(anchors)

    @classmethod
    def with_genesis(cls) -> InMemoryAnchorStore:
        return cls(TEST_AUDIT_CHAIN.genesis_anchor(DEFAULT_NOW))

    async def latest(self) -> AuditAnchor | None:
        return self.anchors[-1] if self.anchors else None

    async def append(self, anchor: AuditAnchor) -> None:
        self.anchors.append(anchor)
