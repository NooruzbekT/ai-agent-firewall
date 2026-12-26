from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from aff.gateway.domain.policy.model import Policy, RollingLimit, Rule
from aff.gateway.domain.policy.operators import OperatorError, apply, as_number, lookup
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.shared.crypto import normalize_number
from aff.shared.jsontypes import JsonObject

NO_USAGE: Mapping[str, Decimal] = {}


def evaluate(
    policy: Policy,
    action: ActionName,
    agent_id: str,
    params: JsonObject,
    usage: Mapping[str, Decimal] = NO_USAGE,
) -> Decision:
    """deny > require_approval > allow; ничего не совпало -> default effect.

    `matched_rules` — правила, давшие победивший эффект. Условие, которое нельзя вычислить,
    запрещает весь запрос. `usage` — накопленное за окно по id правила с лимитом, без текущей
    операции; нет значения — лимит считается невычислимым.
    """
    matched: list[tuple[Rule, str]] = []
    for rule in policy.rules:
        if not rule.targets(action, agent_id):
            continue
        try:
            reason = _reason(rule, params, usage)
        except OperatorError as exc:
            return Decision.deny(f"Policy rule {rule.id} could not be evaluated: {exc}", rule.id)
        if reason is not None:
            matched.append((rule, reason))

    if not matched:
        return Decision(
            policy.default_effect, (), (f"No policy rule matched; default {policy.default_effect}",)
        )
    effect = Effect.strictest(*(rule.effect for rule, _ in matched))
    winners = [(rule.id, reason) for rule, reason in matched if rule.effect is effect]
    return Decision(effect, tuple(i for i, _ in winners), tuple(reason for _, reason in winners))


def _reason(rule: Rule, params: JsonObject, usage: Mapping[str, Decimal]) -> str | None:
    """None — правило не сработало."""
    if not all(apply(c.op, lookup(params, c.field), c.value) for c in rule.conditions):
        return None
    if rule.limit is None:
        return rule.reason or f"Rule {rule.id}"
    excess = _excess(rule.limit, params, usage.get(rule.id))
    return None if excess is None else f"{rule.reason or f'Лимит {rule.id}'}: {excess}"


def _excess(limit: RollingLimit, params: JsonObject, used: Decimal | None) -> str | None:
    """Продолжение `reason` правила: что считается и за какое окно, говорит сам `reason`."""
    amount = Decimal(1) if limit.field is None else as_number(params.get(limit.field))
    if used is None:
        raise OperatorError("accumulated amount is unknown")
    if amount is None or amount < 0:
        raise OperatorError(f"limit needs a non-negative number in {limit.field!r}")
    if used + amount <= limit.maximum:
        return None
    same = f"при том же {', '.join(limit.group_by)} " if limit.group_by else ""
    return (
        f"{same}уже {_spoken(used)}, эта операция доведёт до {_spoken(used + amount)}"
        f" при лимите {_spoken(limit.maximum)}"
    )


def _spoken(value: Decimal) -> str:
    """`4500.50` -> `4 500,5`."""
    return f"{Decimal(normalize_number(value)):,f}".replace(",", " ").replace(".", ",")
