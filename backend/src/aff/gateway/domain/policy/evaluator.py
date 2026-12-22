from __future__ import annotations

from aff.gateway.domain.policy.model import Policy, Rule
from aff.gateway.domain.policy.operators import OperatorError, apply, lookup
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.shared.jsontypes import JsonObject


def _matches(rule: Rule, params: JsonObject) -> bool:
    return all(apply(c.op, lookup(params, c.field), c.value) for c in rule.conditions)


def evaluate(policy: Policy, action: ActionName, agent_id: str, params: JsonObject) -> Decision:
    """deny > require_approval > allow; ничего не совпало -> default effect.

    `matched_rules` — правила, давшие победивший эффект. Условие, которое нельзя вычислить,
    запрещает весь запрос.
    """
    matched: list[Rule] = []
    for rule in policy.rules:
        if not rule.targets(action, agent_id):
            continue
        try:
            if _matches(rule, params):
                matched.append(rule)
        except OperatorError as exc:
            return Decision.deny(f"Policy rule {rule.id} could not be evaluated: {exc}", rule.id)

    if not matched:
        return Decision(
            policy.default_effect, (), (f"No policy rule matched; default {policy.default_effect}",)
        )
    effect = Effect.strictest(*(rule.effect for rule in matched))
    winners = [rule for rule in matched if rule.effect is effect]
    return Decision(
        effect,
        tuple(rule.id for rule in winners),
        tuple(rule.reason or f"Rule {rule.id}" for rule in winners),
    )
