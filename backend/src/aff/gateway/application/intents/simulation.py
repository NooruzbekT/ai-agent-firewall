from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from aff.gateway.domain.connectors import ActionSpec, SimulationResult
from aff.gateway.domain.ports.connector import ConnectorPort
from aff.gateway.domain.ports.uow import UnitOfWork
from aff.gateway.domain.services.risk_scorer import COUNTERPARTY_FIELD, RiskContext, score
from aff.gateway.domain.value_objects.enums import Simulation
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment
from aff.shared.jsontypes import JsonObject, JsonValue


async def simulate(
    connector: ConnectorPort, spec: ActionSpec, params: JsonObject
) -> SimulationResult:
    if spec.simulation is Simulation.NONE:
        # Не fail-open: combine() поднимает `simulation: none` минимум до require_approval.
        return SimulationResult(ok=True, would_succeed=True)
    try:
        return await connector.simulate(spec, params)
    except Exception as exc:
        # Fail closed: любой дефект коннектора — проваленная симуляция.
        return SimulationResult.failed(f"simulation_error:{type(exc).__name__}")


def preview_of(spec: ActionSpec, simulation: SimulationResult) -> Preview:
    return Preview(
        simulation=spec.simulation,
        reversibility=spec.reversibility,
        would_succeed=simulation.would_succeed,
        before=_exact_object(simulation.before),
        after=_exact_object(simulation.after),
        diff=tuple(DiffItem(d.path, _exact(d.before), _exact(d.after)) for d in simulation.diff),
        error=simulation.error,
    )


def _exact(value: JsonValue) -> JsonValue:
    """float -> Decimal, как после чтения из базы: иначе предпросмотр в памяти и он же
    сохранённый различались бы."""
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, Mapping):
        return _exact_object(value)
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [_exact(v) for v in value]
    return value


def _exact_object(value: JsonObject) -> JsonObject:
    return {k: _exact(v) for k, v in value.items()}


async def assess(
    uow: UnitOfWork, spec: ActionSpec, params: JsonObject, simulation: SimulationResult
) -> RiskAssessment:
    seen = await _counterparty_seen(uow, spec, params)
    return score(spec, params, simulation, RiskContext(counterparty_seen=seen))


async def _counterparty_seen(uow: UnitOfWork, spec: ActionSpec, params: JsonObject) -> bool | None:
    field = spec.hint(COUNTERPARTY_FIELD)
    value = params.get(field) if field else None
    if field is None or not isinstance(value, str):
        return None
    return await uow.operations.has_executed(spec.name, field, value)
