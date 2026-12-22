from __future__ import annotations

import pytest

from aff.gateway.domain.policy.model import Policy, Rule
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.decision import Effect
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
