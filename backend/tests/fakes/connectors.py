from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from aff.gateway.domain.connectors import (
    ActionSpec,
    CompensationResult,
    ExecutionOutcome,
    ExecutionResult,
    SimulationResult,
)
from aff.gateway.domain.entities.intent import Intent
from aff.shared.jsontypes import JsonObject


@dataclass
class FakeConnector:
    connector_name: str
    specs: Sequence[ActionSpec]
    simulation: SimulationResult = field(
        default_factory=lambda: SimulationResult(ok=True, would_succeed=True)
    )
    execution: ExecutionResult = field(
        default_factory=lambda: ExecutionResult(ExecutionOutcome.SUCCEEDED, external_ref="ext-1")
    )
    raise_on_simulate: Exception | None = None
    raise_on_execute: Exception | None = None
    simulated: list[JsonObject] = field(default_factory=list)
    executed: list[tuple[JsonObject, str]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.connector_name

    def actions(self) -> Sequence[ActionSpec]:
        return self.specs

    async def read_state(self, spec: ActionSpec, params: JsonObject) -> JsonObject:
        return {}

    async def simulate(self, spec: ActionSpec, params: JsonObject) -> SimulationResult:
        self.simulated.append(params)
        if self.raise_on_simulate is not None:
            raise self.raise_on_simulate
        return self.simulation

    async def execute(
        self, spec: ActionSpec, params: JsonObject, idempotency_key: str
    ) -> ExecutionResult:
        self.executed.append((params, idempotency_key))
        if self.raise_on_execute is not None:
            raise self.raise_on_execute
        return self.execution

    async def compensate(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> CompensationResult:
        return CompensationResult(succeeded=True)

    def compensation_params(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> JsonObject:
        return params

    async def health(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


@dataclass
class FakeNotifier:
    pending: list[str] = field(default_factory=list)
    decided: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    bypass: list[dict[str, int]] = field(default_factory=list)
    fail: bool = False

    async def notify_pending(self, intent: Intent) -> None:
        self._maybe_fail()
        self.pending.append(intent.id)

    async def notify_decided(self, intent: Intent) -> None:
        self._maybe_fail()
        self.decided.append(intent.id)

    async def notify_alert(self, message: str, details: Mapping[str, object]) -> None:
        self._maybe_fail()
        self.alerts.append(message)

    async def notify_bypass(self, counts: Mapping[str, int]) -> None:
        self._maybe_fail()
        self.bypass.append(dict(counts))

    def _maybe_fail(self) -> None:
        if self.fail:
            raise RuntimeError("notifier is down")
