from __future__ import annotations

from types import TracebackType
from typing import Protocol, Self

from aff.gateway.domain.ports.repositories import (
    AuditRepository,
    IntentRepository,
    KeyValueRepository,
    OperationRepository,
    TokenRepository,
)


class UnitOfWork(Protocol):
    """Одна транзакция БД; выход без commit() — откат.

    Вызовы коннекторов и нотификатора внутри открытого unit of work запрещены.
    """

    intents: IntentRepository
    tokens: TokenRepository
    operations: OperationRepository
    audit: AuditRepository
    kv: KeyValueRepository

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class UnitOfWorkFactory(Protocol):
    def __call__(self, *, read_only: bool = False) -> UnitOfWork:
        """read_only: снимок без блокировки записи; commit() бросает исключение."""
        ...
