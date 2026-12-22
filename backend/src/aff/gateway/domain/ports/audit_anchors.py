from __future__ import annotations

from typing import Protocol

from aff.gateway.domain.entities.audit_event import AuditAnchor


class AuditAnchorStore(Protocol):
    """Хранилище якорей вне БД журнала: кто переписал БД, не должен переписать и его."""

    async def latest(self) -> AuditAnchor | None:
        """Последний якорь; None — якорей нет. Нечитаемая последняя запись — якорь с пустым
        `mac`, сверка его не примет."""
        ...

    async def append(self, anchor: AuditAnchor) -> None: ...
