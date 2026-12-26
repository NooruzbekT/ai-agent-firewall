from __future__ import annotations

import asyncio
from dataclasses import dataclass

from aff.gateway.application.admin.probe import READ_TIMEOUT, probe, read_all
from aff.gateway.application.catalog import ActionCatalog
from aff.gateway.application.dto import ActionInfo
from aff.gateway.domain.errors import ErrorCode
from aff.gateway.domain.ports.connector import (
    ConnectorPort,
    ConnectorRegistry,
    DemoControls,
    ResourceInfo,
    ResourceReader,
)


@dataclass(frozen=True, slots=True)
class ConnectorStatus:
    name: str
    healthy: bool
    actions: tuple[ActionInfo, ...]
    resources: tuple[ResourceInfo, ...]
    demo_controls: bool
    chaos_mode: str | None = None
    error: str | None = None


class ListConnectors:
    def __init__(
        self, *, registry: ConnectorRegistry, catalog: ActionCatalog, demo_mode: bool
    ) -> None:
        self._registry = registry
        self._catalog = catalog
        self._demo_mode = demo_mode

    async def __call__(self) -> tuple[ConnectorStatus, ...]:
        actions = self._catalog.actions()
        return tuple(
            await asyncio.gather(*(self._status(c, actions) for c in self._registry.all()))
        )

    async def _status(
        self, connector: ConnectorPort, actions: tuple[ActionInfo, ...]
    ) -> ConnectorStatus:
        demo = self._demo_mode and isinstance(connector, DemoControls)
        error, chaos = await asyncio.gather(self._error(connector), self._chaos(connector))
        return ConnectorStatus(
            name=connector.name,
            healthy=error is None,
            error=error,
            actions=tuple(a for a in actions if a.spec.connector == connector.name),
            resources=(
                tuple(connector.resources()) if isinstance(connector, ResourceReader) else ()
            ),
            demo_controls=demo,
            chaos_mode=chaos,
        )

    @staticmethod
    async def _error(connector: ConnectorPort) -> str | None:
        """/health отвечает и при сбое самих операций, поэтому читаются и ресурсы."""
        (healthy, _), resources = await asyncio.gather(
            probe(connector.health(), "health", within=READ_TIMEOUT, connector=connector.name),
            read_all(connector),
        )
        if not healthy:
            return str(ErrorCode.CONNECTOR_UNAVAILABLE)
        return next((error for _, _, error in resources if error is not None), None)

    async def _chaos(self, connector: ConnectorPort) -> str | None:
        if not self._demo_mode or not isinstance(connector, DemoControls):
            return None
        mode, _ = await probe(
            connector.chaos_mode(), "chaos", within=READ_TIMEOUT, connector=connector.name
        )
        return mode
