from __future__ import annotations

from collections.abc import Sequence

from aff.gateway.domain.connectors import ActionSpec, SimulationResult
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Simulation
from aff.gateway.domain.value_objects.risk import RiskLevel

RULE_SHADOW_FAILED = "shadow_failed"
RULE_SIMULATION = "simulation"
RULE_NO_SIMULATION = "manifest:simulation_none"
RULE_IRREVERSIBLE = "manifest:irreversible"
RULE_TAINT_PREFIX = "taint:"
RULE_RISK_PREFIX = "risk:"
RULE_HUMAN_APPROVED = "approval:human"


def _at_least(decision: Decision, effect: Effect, reason: str, rule: str) -> Decision:
    if decision.effect.severity >= effect.severity:
        return decision
    return decision.escalate(effect, reason, rule)


def require_human_for_risk(decision: Decision, level: RiskLevel) -> Decision:
    return _at_least(
        decision,
        Effect.REQUIRE_APPROVAL,
        f"Risk level is {level}",
        f"{RULE_RISK_PREFIX}{level}",
    )


def combine(
    policy: Decision,
    spec: ActionSpec,
    simulation: SimulationResult,
    tainted_by: Sequence[str] = (),
    high_risk: RiskLevel | None = None,
) -> Decision:
    """Эффект никогда не понижается. `high_risk` задан, когда риск достиг порога политики."""
    decision = policy
    if not simulation.ok:
        decision = decision.escalate(
            Effect.DENY,
            f"Shadow execution failed: {simulation.error or 'unknown error'}",
            RULE_SHADOW_FAILED,
        )
    elif not simulation.would_succeed:
        decision = decision.escalate(
            Effect.DENY,
            f"Simulation predicts failure: {simulation.error or 'unknown error'}",
            RULE_SIMULATION,
        )
    if spec.simulation is Simulation.NONE:
        decision = _at_least(
            decision, Effect.REQUIRE_APPROVAL, "Action has no simulation", RULE_NO_SIMULATION
        )
    if spec.is_irreversible:
        decision = _at_least(
            decision, Effect.REQUIRE_APPROVAL, "Action is irreversible", RULE_IRREVERSIBLE
        )
    if high_risk is not None:
        decision = require_human_for_risk(decision, high_risk)
    # Rule of Two: после недоверенного чтения изменение состояния — только через человека, даже
    # в пределах политики. Пишется и поверх require_approval: человек видит источник риска.
    if tainted_by and decision.effect is not Effect.DENY:
        decision = decision.escalate(
            Effect.REQUIRE_APPROVAL,
            "Agent read untrusted data in this session: " + ", ".join(tainted_by),
            RULE_TAINT_PREFIX + ",".join(tainted_by),
        )
    return decision
