from __future__ import annotations

from decimal import Decimal

import pytest

from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.policy.model import Condition, Operator, Policy, ReadRule, Rule
from aff.gateway.domain.policy.operators import MISSING, OperatorError, apply, lookup
from aff.gateway.domain.policy.regex_guard import has_nested_quantifier
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.shared.jsontypes import JsonObject, JsonValue

TRANSFER = ActionName("bank", "transfer")


class TestLookup:
    def test_top_level_and_nested(self) -> None:
        params: JsonObject = {"amount": Decimal(5), "meta": {"source": "crm"}}
        assert lookup(params, "amount") == Decimal(5)
        assert lookup(params, "meta.source") == "crm"

    @pytest.mark.parametrize("path", ["missing", "amount.inner", "meta.other"])
    def test_missing(self, path: str) -> None:
        assert lookup({"amount": Decimal(5), "meta": {}}, path) is MISSING


class TestOperators:
    @pytest.mark.parametrize(
        ("op", "actual", "expected", "result"),
        [
            (Operator.EQ, Decimal("100.00"), 100, True),
            (Operator.EQ, "ACC-1", "ACC-1", True),
            (Operator.NE, "a", "b", True),
            (Operator.GT, Decimal("1000.01"), 1000, True),
            (Operator.GT, Decimal("1000.00"), 1000, False),
            (Operator.GTE, Decimal("1000.00"), 1000, True),
            (Operator.LT, 5, Decimal("5.5"), True),
            (Operator.LTE, Decimal("0.1"), 0.1, True),
            (Operator.IN, "ACC-1", ["ACC-1", "ACC-2"], True),
            (Operator.IN, Decimal("2.0"), [1, 2], True),
            (Operator.NOT_IN, "ACC-9", ["ACC-1", "ACC-2"], True),
            (Operator.NOT_IN, "ACC-1", ["ACC-1"], False),
            (Operator.CONTAINS_ANY, ["id", "email"], ["email", "phone"], True),
            (Operator.CONTAINS_ANY, ["id", "name"], ["email", "phone"], False),
            (Operator.MATCHES, "s3://internal-reports", r"s3://internal-.*", True),
            (Operator.MATCHES, "s3://internal-reports/x", r"s3://internal-reports", False),
            (Operator.PRESENT, "", None, True),
            (Operator.PRESENT, None, None, True),
        ],
    )
    def test_apply(
        self, op: Operator, actual: JsonValue, expected: JsonValue, result: bool
    ) -> None:
        assert apply(op, actual, expected) is result

    @pytest.mark.parametrize("op", list(Operator))
    def test_missing_field_never_matches(self, op: Operator) -> None:
        expected: JsonValue = (
            ["x"] if op in {Operator.IN, Operator.NOT_IN, Operator.CONTAINS_ANY} else "x"
        )
        assert apply(op, MISSING, expected) is False

    @pytest.mark.parametrize(
        ("op", "actual", "expected"),
        [
            (Operator.GT, "1000", 5),
            (Operator.GT, True, 0),
            (Operator.LT, Decimal(1), "2"),
            (Operator.IN, "a", "abc"),
            (Operator.CONTAINS_ANY, "email", ["email"]),
            (Operator.MATCHES, Decimal(1), "1"),
            (Operator.EQ, True, 1),
            (Operator.EQ, 1, True),
            (Operator.EQ, Decimal("9000.00"), "9000.00"),
            (Operator.NE, "ACC-1", 1),
            (Operator.IN, "ACC-1", ["ACC-1", 2]),
            (Operator.NOT_IN, Decimal(5), ["5"]),
            (Operator.CONTAINS_ANY, ["email"], [1]),
        ],
    )
    def test_type_mismatch_raises(
        self, op: Operator, actual: JsonValue, expected: JsonValue
    ) -> None:
        with pytest.raises(OperatorError):
            apply(op, actual, expected)


class TestConditionValidation:
    def test_list_operator_needs_list(self) -> None:
        with pytest.raises(ValueError, match="list"):
            Condition("to_account", Operator.NOT_IN, "ACC-1")

    @pytest.mark.parametrize("op", [Operator.IN, Operator.NOT_IN, Operator.CONTAINS_ANY])
    def test_empty_list_is_rejected(self, op: Operator) -> None:
        with pytest.raises(ValueError, match="non-empty list"):
            Condition("fields", op, [])

    def test_rule_for_nobody_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="agents must not be empty"):
            Rule("r", "*", Effect.DENY, agents=())

    def test_present_takes_no_value(self) -> None:
        with pytest.raises(ValueError, match="takes no value"):
            Condition("email", Operator.PRESENT, "x")

    def test_invalid_regex(self) -> None:
        with pytest.raises(ValueError, match="regex"):
            Condition("destination", Operator.MATCHES, "(")

    def test_invalid_action_pattern(self) -> None:
        with pytest.raises(ValueError, match="pattern"):
            Rule("r", "bank.", Effect.ALLOW)

    @pytest.mark.parametrize("value", [Decimal("NaN"), float("inf"), "10000", True, None, [1]])
    def test_order_operator_needs_finite_number(self, value: JsonValue) -> None:
        with pytest.raises(ValueError, match="finite number"):
            Condition("amount", Operator.GT, value)

    @pytest.mark.parametrize("pattern", [r"(a+)+", r"^(\w+\s?)*$", r"(?:x*y){2,}", r"((ab)+c)*"])
    def test_catastrophic_regex_rejected(self, pattern: str) -> None:
        with pytest.raises(ValueError, match="nested quantifiers"):
            Condition("destination", Operator.MATCHES, pattern)

    def test_allow_default_rejected(self) -> None:
        with pytest.raises(ValueError, match="fail closed"):
            Policy((), default_effect=Effect.ALLOW)

    def test_duplicate_rule_ids(self) -> None:
        with pytest.raises(ValueError, match="duplicate"):
            Policy((Rule("r", "*", Effect.ALLOW), Rule("r", "*", Effect.DENY)))


class TestRegexGuard:
    @pytest.mark.parametrize(
        ("pattern", "nested"),
        [
            (r"(a+)+", True),
            (r"(a*)*", True),
            (r"(a+){2}", True),
            (r"(a{2,})+", True),
            (r"(a+){1,20}", True),
            (r"(a+){0,1}", False),
            (r"(?P<x>\d+)*", True),
            (r"s3://internal-.*", False),
            (r"(a+)?", False),
            (r"(ab)+", False),
            (r"(a{1})+", False),
            (r"([+*])+", False),
            (r"(\+)+", False),
            (r"\(a+\)+", False),
            (r"[(a+)]+", False),
            (r"a{}", False),
        ],
    )
    def test_detection(self, pattern: str, nested: bool) -> None:
        assert has_nested_quantifier(pattern) is nested


class TestEvaluate:
    def test_nothing_matched_uses_default(self) -> None:
        decision = evaluate(Policy(()), TRANSFER, "agent", {})
        assert decision.effect is Effect.DENY
        assert decision.matched_rules == ()

    def test_strictest_effect_wins_and_lists_winners(self) -> None:
        policy = Policy(
            (
                Rule("allow", "bank.*", Effect.ALLOW),
                Rule("a1", "bank.transfer", Effect.REQUIRE_APPROVAL, reason="big"),
                Rule("a2", "*", Effect.REQUIRE_APPROVAL),
            )
        )
        decision = evaluate(policy, TRANSFER, "agent", {})
        assert decision.effect is Effect.REQUIRE_APPROVAL
        assert decision.matched_rules == ("a1", "a2")
        assert decision.reasons == ("big", "Rule a2")

    def test_agent_scoping(self) -> None:
        policy = Policy((Rule("only-ops", "*", Effect.ALLOW, agents=("ops-agent",)),))
        assert evaluate(policy, TRANSFER, "ops-agent", {}).effect is Effect.ALLOW
        assert evaluate(policy, TRANSFER, "other", {}).effect is Effect.DENY

    def test_read_rule_for_nobody_opens_nothing(self) -> None:
        accounts = ActionName("bank", "accounts")
        assert ReadRule("bank.accounts").allows(accounts, "agent")
        assert not ReadRule("bank.accounts", agents=()).allows(accounts, "agent")

    def test_all_conditions_must_hold(self) -> None:
        rule = Rule(
            "r",
            "bank.transfer",
            Effect.ALLOW,
            conditions=(
                Condition("amount", Operator.LT, 100),
                Condition("to_account", Operator.EQ, "ACC-1002"),
            ),
        )
        policy = Policy((rule,))
        ok: JsonObject = {"amount": Decimal(5), "to_account": "ACC-1002"}
        assert evaluate(policy, TRANSFER, "a", ok).effect is Effect.ALLOW
        assert evaluate(policy, TRANSFER, "a", {**ok, "to_account": "X"}).effect is Effect.DENY

    def test_unevaluable_condition_denies(self) -> None:
        policy = Policy(
            (
                Rule("allow", "*", Effect.ALLOW),
                Rule(
                    "cmp",
                    "*",
                    Effect.REQUIRE_APPROVAL,
                    conditions=(Condition("amount", Operator.GT, 5),),
                ),
            ),
        )
        decision = evaluate(policy, TRANSFER, "a", {"amount": "lots"})
        assert decision.effect is Effect.DENY
        assert decision.matched_rules == ("cmp",)

    def test_quoted_number_in_deny_rule_fails_closed(self) -> None:
        policy = Policy(
            (
                Rule("allow", "*", Effect.ALLOW),
                Rule(
                    "not-this-sum",
                    "*",
                    Effect.DENY,
                    conditions=(Condition("amount", Operator.NE, "9000.00"),),
                ),
            ),
        )
        decision = evaluate(policy, TRANSFER, "a", {"amount": Decimal("10")})
        assert decision.effect is Effect.DENY
        assert decision.matched_rules == ("not-this-sum",)
