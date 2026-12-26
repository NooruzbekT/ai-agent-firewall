from __future__ import annotations

import sqlite3
from types import TracebackType
from typing import Self

from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aff.gateway.domain.errors import StorageBusyError
from aff.gateway.domain.ports.repositories import (
    AuditRepository,
    IntentRepository,
    KeyValueRepository,
    OperationRepository,
    TokenRepository,
)
from aff.gateway.domain.services.audit_chain import AuditChain
from aff.gateway.infrastructure.db.repositories import (
    SqlAuditRepository,
    SqlIntentRepository,
    SqlKeyValueRepository,
    SqlOperationRepository,
    SqlTokenRepository,
)
from aff.gateway.infrastructure.db.session import session_factory


def _is_busy(exc: OperationalError) -> bool:
    """Младший байт — основной код SQLite, старшие уточняют его (BUSY_SNAPSHOT и др.)."""
    code = getattr(exc.orig, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF == sqlite3.SQLITE_BUSY


class SqlUnitOfWork:
    intents: IntentRepository
    tokens: TokenRepository
    operations: OperationRepository
    audit: AuditRepository
    kv: KeyValueRepository

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], chain: AuditChain, *, read_only: bool
    ) -> None:
        self._sessions = sessions
        self._chain = chain
        self._read_only = read_only
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("unit of work is not reentrant")
        session = self._sessions()
        self._session = session
        self.intents = SqlIntentRepository(session)
        self.tokens = SqlTokenRepository(session)
        self.operations = SqlOperationRepository(session)
        self.audit = SqlAuditRepository(session, self._chain)
        self.kv = SqlKeyValueRepository(session)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session, self._session = self._session, None
        if session is None:
            return
        try:
            await session.rollback()
        finally:
            await session.close()
        if isinstance(exc, OperationalError) and _is_busy(exc):
            raise StorageBusyError from exc

    async def commit(self) -> None:
        if self._read_only:
            raise RuntimeError("read-only unit of work cannot commit")
        await self._active().commit()

    async def rollback(self) -> None:
        await self._active().rollback()

    def _active(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("unit of work is not active")
        return self._session


class SqlUnitOfWorkFactory:
    def __init__(self, engine: AsyncEngine, chain: AuditChain) -> None:
        self._chain = chain
        self._sessions = session_factory(engine)
        self._read_sessions = session_factory(engine, read_only=True)

    def __call__(self, *, read_only: bool = False) -> SqlUnitOfWork:
        sessions = self._read_sessions if read_only else self._sessions
        return SqlUnitOfWork(sessions, self._chain, read_only=read_only)
