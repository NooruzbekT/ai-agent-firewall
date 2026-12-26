from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from aff.gateway.domain.connectors import ActionSpec, SimulationResult
from aff.gateway.domain.value_objects.enums import Simulation
from aff.gateway.domain.value_objects.risk import RiskAssessment
from aff.shared.jsontypes import JsonObject, JsonValue

AMOUNT_FIELD = "amount_field"
BALANCE_FROM = "balance_from"
COUNTERPARTY_FIELD = "counterparty_field"
PII_FIELD = "pii_field"
PII_VALUES = "pii_values"
_SOURCE_BALANCE = "of source balance"


@dataclass(frozen=True, slots=True)
class RiskWeights:
    balance_share_max: int = 40
    large_amount: Decimal = Decimal(1000)
    large_amount_points: int = 15
    very_large_amount: Decimal = Decimal(5000)
    very_large_amount_points: int = 35
    new_counterparty_points: int = 15
    irreversible_points: int = 30
    no_simulation_points: int = 20
    pii_points: int = 25
    would_fail_points: int = 20


@dataclass(frozen=True, slots=True)
class RiskContext:
    """Факты, требующие истории; None — неизвестно, баллов не добавляет."""

    counterparty_seen: bool | None = None


def _decimal(value: JsonValue | None) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | float | str):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    return None


def _source_balance(spec: ActionSpec, params: JsonObject, sim: SimulationResult) -> Decimal | None:
    field = spec.hint(BALANCE_FROM)
    account = params.get(field) if field else None
    if not isinstance(account, str):
        return None
    state = sim.before.get(account)
    if not isinstance(state, Mapping):
        return None
    return _decimal(state.get("balance"))


def score(
    spec: ActionSpec,
    params: JsonObject,
    simulation: SimulationResult,
    context: RiskContext | None = None,
    weights: RiskWeights | None = None,
) -> RiskAssessment:
    ctx = context or RiskContext()
    w = weights or RiskWeights()
    if not simulation.ok:
        return RiskAssessment.of(100, ("shadow execution failed",))

    points = 0
    factors: list[str] = []
    private_points = 0

    amount_field = spec.hint(AMOUNT_FIELD)
    amount = _decimal(params.get(amount_field)) if amount_field else None
    if amount is not None:
        balance = _source_balance(spec, params, simulation)
        if balance is not None:
            share = Decimal(1) if balance <= 0 else min(Decimal(1), amount / balance)
            share_points = int((share * w.balance_share_max).to_integral_value())
            if share_points:
                points += share_points
                private_points += share_points
                factors.append(f"amount is {int(share * 100)}% {_SOURCE_BALANCE}")
        if amount > w.large_amount:
            points += w.large_amount_points
            factors.append(f"amount above {w.large_amount}")
        if amount > w.very_large_amount:
            points += w.very_large_amount_points
            factors.append(f"amount above {w.very_large_amount}")

    if spec.hint(COUNTERPARTY_FIELD) and ctx.counterparty_seen is False:
        points += w.new_counterparty_points
        factors.append("counterparty not seen before")

    if spec.is_irreversible:
        points += w.irreversible_points
        factors.append("action is irreversible")

    if spec.simulation is Simulation.NONE:
        points += w.no_simulation_points
        factors.append("no simulation available")

    pii_field = spec.hint(PII_FIELD)
    requested = params.get(pii_field) if pii_field else None
    if isinstance(requested, Sequence) and not isinstance(requested, str):
        pii = sorted(set(spec.hint_list(PII_VALUES)) & {str(v) for v in requested})
        if pii:
            points += w.pii_points
            factors.append(f"personal data requested: {', '.join(pii)}")

    if not simulation.would_succeed:
        points += w.would_fail_points
        factors.append("simulation predicts failure")

    return RiskAssessment.of(
        points,
        tuple(factors),
        agent_score=points - private_points,
        agent_factors=tuple(f for f in factors if not f.endswith(_SOURCE_BALANCE)),
    )
