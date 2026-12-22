from __future__ import annotations

import asyncio
from dataclasses import dataclass

from aff.gateway.application.admin.probe import probe
from aff.gateway.application.catalog import ActionCatalog
from aff.gateway.application.dto import ActionInfo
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
        healthy, _ = await probe(connector.health(), "health", connector=connector.name)
        demo = self._demo_mode and isinstance(connector, DemoControls)
        chaos = None
        if isinstance(connector, DemoControls) and self._demo_mode:
            chaos, _ = await probe(connector.chaos_mode(), "chaos", connector=connector.name)
        return ConnectorStatus(
            name=connector.name,
            healthy=bool(healthy),
            actions=tuple(a for a in actions if a.spec.connector == connector.name),
            resources=(
                tuple(connector.resources()) if isinstance(connector, ResourceReader) else ()
            ),
            demo_controls=demo,
            chaos_mode=chaos,
        )
