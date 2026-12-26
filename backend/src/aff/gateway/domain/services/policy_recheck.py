from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.policy.evaluator import NO_USAGE, evaluate
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.services.decision_combiner import require_human_for_risk
from aff.gateway.domain.value_objects.decision import Decision, Effect


def blocking_decision(
    policy: Policy,
    intent: Intent,
    *,
    human_approved: bool,
    usage: Mapping[str, Decimal] = NO_USAGE,
) -> Decision | None:
    """Решение текущей политики, если оно теперь не пускает intent; None — пускает.

    Пересчитываются только правила и порог риска: симуляция и combine() уже учтены в сохранённом
    решении, а ослабление политики его не отменяет. `require_approval` пропускает только intent,
    который одобрил человек. `usage` — как у `evaluate`, без самой заявки.
    """
    current = evaluate(policy, intent.action, intent.agent_id, intent.params, usage)
    if policy.needs_human_at(intent.risk.level):
        current = require_human_for_risk(current, intent.risk.level)
    if current.effect is Effect.DENY:
        return current
    if current.effect is Effect.REQUIRE_APPROVAL and not human_approved:
        return current
    return None
