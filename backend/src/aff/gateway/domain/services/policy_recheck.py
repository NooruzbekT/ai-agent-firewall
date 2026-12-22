from __future__ import annotations

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.value_objects.decision import Decision, Effect


def blocking_decision(policy: Policy, intent: Intent, *, human_approved: bool) -> Decision | None:
    """Решение текущей политики, если оно теперь не пускает intent; None — пускает.

    Пересчитывается только политика: симуляция и combine() уже учтены в сохранённом решении,
    а ослабление политики его не отменяет. `require_approval` пропускает только intent,
    который одобрил человек.
    """
    current = evaluate(policy, intent.action, intent.agent_id, intent.params)
    if current.effect is Effect.DENY:
        return current
    if current.effect is Effect.REQUIRE_APPROVAL and not human_approved:
        return current
    return None
