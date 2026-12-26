from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from aff.gateway.domain.connectors import (
    ActionSpec,
    CompensationResult,
    ExecutionResult,
    SecurityEvent,
    SimulationResult,
)
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonObject


class ConnectorPort(Protocol):
    @property
    def name(self) -> str: ...

    def actions(self) -> Sequence[ActionSpec]: ...

    async def read_state(self, spec: ActionSpec, params: JsonObject) -> JsonObject: ...

    async def simulate(self, spec: ActionSpec, params: JsonObject) -> SimulationResult:
        """Не должен писать в целевую систему. При неизменном состоянии цели результат одинаков
        (метки времени могут отличаться): иначе одобрение каждый раз видит новый предпросмотр."""
        ...

    async def execute(
        self, spec: ActionSpec, params: JsonObject, idempotency_key: str
    ) -> ExecutionResult: ...

    async def compensate(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> CompensationResult: ...

    def compensation_params(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> JsonObject:
        """Params того же действия, которое по сути выполнит компенсация: по ним политика решает,
        может ли агент откатить сам. Отмена вроде обратного перевода — исходные params."""
        ...

    async def health(self) -> bool: ...


@runtime_checkable
class SecurityEventSource(Protocol):
    """Необязательный: для целевых систем с журналом отклонённых обращений."""

    async def fetch_security_events(self, after_id: str | None) -> Sequence[SecurityEvent]:
        """Страница событий строго после `after_id`, по возрастанию id."""
        ...


@runtime_checkable
class DemoControls(Protocol):
    """Необязательный: инъекция хаоса и сброс данных, только при DEMO_MODE."""

    async def set_chaos(self, mode: str) -> None: ...

    async def chaos_mode(self) -> str: ...

    async def reset(self) -> None: ...


@dataclass(frozen=True, slots=True)
class ResourceInfo:
    name: str
    description: str = ""
    # Что из данных ресурса видит агент через /v1/read; остальное скрыто.
    agent_fields: frozenset[str] = frozenset()
    # Прочитавший сеанс помечается; поле вне `agent_fields` не помечает.
    untrusted_fields: frozenset[str] = frozenset()

    def taint_sources(self, connector: str) -> tuple[str, ...]:
        visible = self.untrusted_fields & self.agent_fields
        return tuple(f"{connector}.{self.name}.{f}" for f in sorted(visible))


@runtime_checkable
class ResourceReader(Protocol):
    """Необязательный: read-only коллекции из манифеста (`resources:`)."""

    def resources(self) -> Sequence[ResourceInfo]: ...

    async def read_resource(self, name: str) -> JsonObject: ...


class ConnectorRegistry(Protocol):
    def get(self, name: str) -> ConnectorPort | None: ...

    def all(self) -> Sequence[ConnectorPort]: ...

    def find_action(self, action: ActionName) -> tuple[ConnectorPort, ActionSpec] | None: ...
