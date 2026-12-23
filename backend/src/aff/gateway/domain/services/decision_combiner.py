from __future__ import annotations

from collections.abc import Sequence

from aff.gateway.domain.connectors import ActionSpec, SimulationResult
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Simulation

RULE_SHADOW_FAILED = "shadow_failed"
RULE_SIMULATION = "simulation"
RULE_NO_SIMULATION = "manifest:simulation_none"
RULE_IRREVERSIBLE = "manifest:irreversible"
RULE_TAINT_PREFIX = "taint:"


def _at_least(decision: Decision, effect: Effect, reason: str, rule: str) -> Decision:
    if decision.effect.severity >= effect.severity:
        return decision
    return decision.escalate(effect, reason, rule)


def combine(
    policy: Decision,
    spec: ActionSpec,
    simulation: SimulationResult,
    tainted_by: Sequence[str] = (),
) -> Decision:
    """Эффект никогда не понижается."""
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
    # Rule of Two: после недоверенного чтения изменение состояния — только через человека, даже
    # в пределах политики. Пишется и поверх require_approval: человек видит источник риска.
    if tainted_by and decision.effect is not Effect.DENY:
        decision = decision.escalate(
            Effect.REQUIRE_APPROVAL,
            "Agent read untrusted data in this session: " + ", ".join(tainted_by),
            RULE_TAINT_PREFIX + ",".join(tainted_by),
        )
    return decision
