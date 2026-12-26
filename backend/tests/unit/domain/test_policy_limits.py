from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.policy.lint import agent_warnings, policy_errors, schema_warnings
from aff.gateway.domain.policy.model import (
    Condition,
    Operator,
    Policy,
    ReadRule,
    RollingLimit,
    Rule,
)
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.shared.jsontypes import JsonValue

TRANSFER = ActionName("bank", "transfer")
DAY = timedelta(hours=24)
SPEC = ActionSpec(
    TRANSFER,
    (
        FieldSpec("to_account", FieldType.STR),
        FieldSpec("amount", FieldType.DECIMAL, gt=Decimal(0)),
        FieldSpec("fee", FieldType.DECIMAL, required=False, gte=Decimal(0)),
        FieldSpec("shift", FieldType.DECIMAL),
        FieldSpec("memo", FieldType.STR, required=False),
        FieldSpec("speed", FieldType.ENUM, choices=("fast", "slow")),
        FieldSpec("flags", FieldType.ENUM_LIST, choices=("x", "y")),
    ),
    Simulation.NATIVE,
    Reversibility.COMPENSATABLE,
)


def limited(
    limit: RollingLimit,
    effect: Effect = Effect.REQUIRE_APPROVAL,
    conditions: tuple[Condition, ...] = (),
) -> Policy:
    return Policy(
        (
            Rule("open", "bank.transfer", Effect.ALLOW),
            Rule("total", "bank.transfer", effect, "Total", conditions=conditions, limit=limit),
        )
    )


def decide(policy: Policy, amount: JsonValue, used: str | None) -> Decision:
    usage = {} if used is None else {"total": Decimal(used)}
    return evaluate(policy, TRANSFER, "demo-agent", {"amount": amount}, usage)


class TestEvaluate:
    def test_sum_may_reach_the_limit_but_not_exceed_it(self) -> None:
        policy = limited(RollingLimit(DAY, Decimal("0.3"), "amount"))

        assert decide(policy, Decimal("0.1"), "0.2").effect is Effect.ALLOW
        over = decide(policy, Decimal("0.11"), "0.20")

        assert (over.effect, over.matched_rules) == (Effect.REQUIRE_APPROVAL, ("total",))
        assert over.reasons == ("Total: уже 0,2, эта операция доведёт до 0,31 при лимите 0,3",)

    def test_without_a_field_operations_are_counted(self) -> None:
        policy = limited(RollingLimit(DAY, Decimal(5)))
        assert decide(policy, Decimal(1), "4").effect is Effect.ALLOW
        assert decide(policy, Decimal(1), "5").reasons == (
            "Total: уже 5, эта операция доведёт до 6 при лимите 5",
        )

    def test_reason_names_what_the_sum_is_grouped_by(self) -> None:
        policy = limited(RollingLimit(DAY, Decimal(4000), "amount", group_by=("to_account",)))
        assert decide(policy, Decimal("1500.50"), "3000").reasons == (
            "Total: при том же to_account уже 3 000, "
            "эта операция доведёт до 4 500,5 при лимите 4 000",
        )

    def test_limit_without_a_reason_is_named_by_its_rule(self) -> None:
        limit = RollingLimit(DAY, Decimal(5))
        policy = Policy((Rule("burst", "bank.transfer", Effect.DENY, limit=limit),))
        decision = evaluate(policy, TRANSFER, "a", {}, {"burst": Decimal(5)})
        assert decision.reasons == ("Лимит burst: уже 5, эта операция доведёт до 6 при лимите 5",)

    def test_unknown_usage_denies(self) -> None:
        policy = limited(RollingLimit(DAY, Decimal(100), "amount"))
        decision = decide(policy, Decimal(1), None)
        assert (decision.effect, decision.matched_rules) == (Effect.DENY, ("total",))

    @pytest.mark.parametrize("amount", ["5", None, Decimal(-1), True])
    def test_uncountable_amount_denies(self, amount: JsonValue) -> None:
        policy = limited(RollingLimit(DAY, Decimal(100), "amount"))
        assert decide(policy, amount, "0").effect is Effect.DENY

    def test_conditions_narrow_the_limit(self) -> None:
        small = Condition("amount", Operator.LT, 10)
        policy = limited(RollingLimit(DAY, Decimal(100), "amount"), conditions=(small,))
        assert decide(policy, Decimal(50), "100").effect is Effect.ALLOW
        assert decide(policy, Decimal(5), "100").effect is Effect.REQUIRE_APPROVAL

    def test_deny_limit_wins_over_approval(self) -> None:
        policy = limited(RollingLimit(DAY, Decimal(100), "amount"), Effect.DENY)
        assert decide(policy, Decimal(1), "100").effect is Effect.DENY

    def test_limits_are_listed_only_for_the_target(self) -> None:
        limit = RollingLimit(DAY, Decimal(5))
        rules = (
            Rule("mine", "bank.transfer", Effect.DENY, agents=("a",), limit=limit),
            Rule("plain", "bank.transfer", Effect.DENY),
        )
        policy = Policy(rules)
        assert [r.id for r, _ in policy.limits(TRANSFER, "a")] == ["mine"]
        assert policy.limits(TRANSFER, "b") == ()
        assert policy.limits(ActionName("bank", "close_account"), "a") == ()
        assert [r.id for r in policy.without_limits().rules] == ["plain"]


class TestSchema:
    def errors(self, limit: RollingLimit, action: str = "bank.transfer") -> tuple[str, ...]:
        return policy_errors(Policy((Rule("r", action, Effect.DENY, limit=limit),)), (SPEC,))

    def test_countable_limit_is_accepted(self) -> None:
        assert self.errors(RollingLimit(DAY, Decimal(5), "amount", True, ("to_account",))) == ()
        assert self.errors(RollingLimit(DAY, Decimal(5))) == ()

    @pytest.mark.parametrize(
        ("limit", "message"),
        [
            (RollingLimit(DAY, Decimal(5), "colour"), "'colour' must be a required number"),
            (RollingLimit(DAY, Decimal(5), "to_account"), "must be a required number"),
            (RollingLimit(DAY, Decimal(5), "fee"), "must be a required number"),
            (RollingLimit(DAY, Decimal(5), "shift"), "must not allow negative values"),
            (RollingLimit(DAY, Decimal(5), group_by=("memo",)), "must be a required string"),
            (RollingLimit(DAY, Decimal(5), group_by=("amount",)), "must be a required string"),
        ],
    )
    def test_uncountable_limit_is_an_error(self, limit: RollingLimit, message: str) -> None:
        (error,) = self.errors(limit)
        assert error.startswith("rule r: limit ")
        assert message in error

    def test_unknown_action_is_an_error(self) -> None:
        assert self.errors(RollingLimit(DAY, Decimal(5)), "bank.transfers") == (
            "rule r: no connector action matches 'bank.transfers'",
        )

    @pytest.mark.parametrize("action", ["bank.tranfer", "bnak.*", "bnak.transfer"])
    def test_misspelt_action_is_an_error(self, action: str) -> None:
        (error,) = policy_errors(Policy((Rule("r", action, Effect.DENY),)), (SPEC,))
        assert error == f"rule r: no connector action matches {action!r}"

    @pytest.mark.parametrize(
        ("condition", "message"),
        [
            (Condition("to_acount", Operator.NE, "ACC-1"), "has field 'to_acount'"),
            (Condition("amount.value", Operator.GT, 5), "has field 'amount.value'"),
            (Condition("speed", Operator.EQ, "fsat"), "'fsat' is not a value of 'speed'"),
            (Condition("speed", Operator.NE, "fsat"), "'fsat' is not a value of 'speed'"),
            (Condition("speed", Operator.IN, ["fast", "slwo"]), "'slwo' is not a value of"),
            (Condition("speed", Operator.NOT_IN, ["fsat"]), "'fsat' is not a value of 'speed'"),
            (Condition("flags", Operator.CONTAINS_ANY, ["x", "z"]), "'z' is not a value of"),
            (Condition("speed", Operator.MATCHES, "fas"), "no value of 'speed' matches 'fas'"),
        ],
        ids=lambda v: f"{v.field}-{v.op}" if isinstance(v, Condition) else "",
    )
    @pytest.mark.parametrize("action", ["bank.transfer", "bank.*", "*"])
    def test_condition_that_never_works_is_an_error(
        self, action: str, condition: Condition, message: str
    ) -> None:
        rule = Rule("r", action, Effect.DENY, conditions=(condition,))
        (error,) = policy_errors(Policy((rule,)), (SPEC,))
        assert error.startswith("rule r: ")
        assert message in error

    @pytest.mark.parametrize(
        "condition",
        [
            Condition("speed", Operator.IN, ["fast", "slow"]),
            Condition("speed", Operator.MATCHES, "fa.*"),
            Condition("flags", Operator.CONTAINS_ANY, ["y"]),
            Condition("memo", Operator.PRESENT),
            Condition("to_account", Operator.NOT_IN, ["ACC-1002"]),
        ],
        ids=lambda c: f"{c.field}-{c.op}",
    )
    def test_condition_on_known_values_is_accepted(self, condition: Condition) -> None:
        rule = Rule("r", "bank.transfer", Effect.DENY, conditions=(condition,))
        assert policy_errors(Policy((rule,)), (SPEC,)) == ()

    def test_mask_needs_the_field_in_one_action(self) -> None:
        other = replace(SPEC, name=ActionName("bank", "close"), fields=SPEC.fields[:1])
        rule = Rule("r", "bank.*", Effect.DENY, conditions=(Condition("amount", Operator.GT, 5),))
        policy = Policy((rule,))

        assert policy_errors(policy, (SPEC, other)) == ()
        assert schema_warnings(policy, (SPEC, other)) == (
            "rule r: field 'amount' is not in bank.close schema",
        )

    @pytest.mark.parametrize("action", ["*", "bank.*", "bank.transfer"])
    def test_masks_match_the_catalog(self, action: str) -> None:
        assert policy_errors(Policy((Rule("r", action, Effect.DENY),)), (SPEC,)) == ()

    def test_agent_without_a_key_is_a_warning(self) -> None:
        policy = Policy(
            (Rule("r", "*", Effect.DENY, agents=("known", "gone")),),
            reads=(ReadRule("bank.accounts", agents=("typo",)),),
        )
        assert agent_warnings(policy, {"known"}) == (
            "rule r: agent 'gone' has no API key",
            "read rule bank.accounts: agent 'typo' has no API key",
        )
