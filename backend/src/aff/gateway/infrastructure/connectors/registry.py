from __future__ import annotations

from collections.abc import Iterable, Sequence

from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.ports.connector import ConnectorPort
from aff.gateway.domain.value_objects.action_name import ActionName


class InMemoryConnectorRegistry:
    def __init__(self, connectors: Iterable[ConnectorPort]) -> None:
        self._connectors: dict[str, ConnectorPort] = {}
        self._actions: dict[str, tuple[ConnectorPort, ActionSpec]] = {}
        for connector in connectors:
            if connector.name in self._connectors:
                raise ValueError(f"duplicate connector {connector.name!r}")
            self._connectors[connector.name] = connector
            for spec in connector.actions():
                if spec.connector != connector.name:
                    raise ValueError(f"{spec.name} declared by connector {connector.name!r}")
                self._actions[str(spec.name)] = (connector, spec)

    def get(self, name: str) -> ConnectorPort | None:
        return self._connectors.get(name)

    def all(self) -> Sequence[ConnectorPort]:
        return tuple(self._connectors.values())

    def find_action(self, action: ActionName) -> tuple[ConnectorPort, ActionSpec] | None:
        return self._actions.get(str(action))
