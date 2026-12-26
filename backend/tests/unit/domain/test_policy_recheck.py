from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from aff.gateway.domain.policy.model import Policy, RollingLimit, Rule
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.risk import RiskAssessment
from tests.unit.domain.helpers import IntentFactory


@pytest.mark.parametrize(
    ("effect", "human_approved", "blocks"),
    [
        (Effect.ALLOW, False, False),
        (Effect.ALLOW, True, False),
        (Effect.REQUIRE_APPROVAL, False, True),
        (Effect.REQUIRE_APPROVAL, True, False),
        (Effect.DENY, False, True),
        (Effect.DENY, True, True),
    ],
)
def test_current_policy_blocks(
    make_intent: IntentFactory, effect: Effect, human_approved: bool, blocks: bool
) -> None:
    policy = Policy((Rule("now", "bank.*", effect),))

    decision = blocking_decision(policy, make_intent(), human_approved=human_approved)

    assert (decision is not None) is blocks
    if decision is not None:
        assert (decision.effect, decision.matched_rules) == (effect, ("now",))


def test_no_matching_rule_falls_back_to_default_deny(make_intent: IntentFactory) -> None:
    policy = Policy((Rule("other", "crm.*", Effect.ALLOW),))
    decision = blocking_decision(policy, make_intent(), human_approved=True)
    assert decision is not None
    assert decision.effect is Effect.DENY


def test_limit_is_checked_again_with_what_was_spent_meanwhile(make_intent: IntentFactory) -> None:
    limit = RollingLimit(timedelta(hours=24), Decimal(1000), "amount")
    rules = (
        Rule("open", "bank.transfer", Effect.ALLOW),
        Rule("daily", "bank.transfer", Effect.REQUIRE_APPROVAL, limit=limit),
    )
    policy, intent = Policy(rules), make_intent()

    def blocked(spent: str, *, human_approved: bool = False) -> bool:
        usage = {"daily": Decimal(spent)}
        decision = blocking_decision(policy, intent, human_approved=human_approved, usage=usage)
        return decision is not None

    assert not blocked("750")
    assert blocked("750.01")
    assert not blocked("750.01", human_approved=True)


def test_risk_threshold_needs_a_human_on_recheck(make_intent: IntentFactory) -> None:
    rules = (Rule("open", "bank.*", Effect.ALLOW),)
    intent = make_intent()
    intent.risk = RiskAssessment.of(100)

    decision = blocking_decision(Policy(rules), intent, human_approved=False)

    assert decision is not None
    assert decision.matched_rules == ("open", "risk:critical")
    assert blocking_decision(Policy(rules), intent, human_approved=True) is None
    disabled = Policy(rules, human_from_risk=None)
    assert blocking_decision(disabled, intent, human_approved=False) is None
