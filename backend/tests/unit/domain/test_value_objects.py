from __future__ import annotations

from decimal import Decimal

import pytest

from aff.gateway.domain.errors import UnknownActionError
from aff.gateway.domain.value_objects.action_name import ActionName, is_valid_action_pattern
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.gateway.domain.value_objects.risk import RiskAssessment, RiskLevel


def test_action_name_parse_and_str() -> None:
    name = ActionName.parse("bank.transfer")
    assert (name.connector, name.action) == ("bank", "transfer")
    assert str(name) == "bank.transfer"


@pytest.mark.parametrize(
    "value", ["bank", "bank.", ".transfer", "bank.transfer.x", "Bank.transfer", "bank.*", ""]
)
def test_action_name_rejects_malformed(value: str) -> None:
    with pytest.raises(UnknownActionError):
        ActionName.parse(value)


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("*", True),
        ("bank.*", True),
        ("bank.transfer", True),
        ("crm.*", False),
        ("bank.close_account", False),
        ("ban.*", False),
    ],
)
def test_action_name_matches(pattern: str, expected: bool) -> None:
    assert ActionName.parse("bank.transfer").matches(pattern) is expected


@pytest.mark.parametrize(
    ("pattern", "valid"),
    [("*", True), ("crm.*", True), ("crm.delete_customer", True), ("*.x", False), ("crm", False)],
)
def test_action_pattern_validation(pattern: str, valid: bool) -> None:
    assert is_valid_action_pattern(pattern) is valid


TRANSFER = ActionName("bank", "transfer")


def test_canonical_params_hash() -> None:
    a = ParamsFingerprint.of(TRANSFER, {"amount": 100, "to_account": "ACC-1002"})
    b = ParamsFingerprint.of(TRANSFER, {"to_account": "ACC-1002", "amount": 100.0})
    c = ParamsFingerprint.of(TRANSFER, {"to_account": " ACC-1002 ", "amount": Decimal("100.00")})
    assert a == b == c
    assert a.matches(c)


def test_params_hash_differs_on_value_or_action() -> None:
    base = ParamsFingerprint.of(TRANSFER, {"amount": 100})
    assert not base.matches(ParamsFingerprint.of(TRANSFER, {"amount": 900}))
    assert not base.matches(ParamsFingerprint.of(ActionName("bank", "reverse"), {"amount": 100}))


@pytest.mark.parametrize("value", ["abc", "G" * 64, "A" * 64])
def test_fingerprint_rejects_bad_hex(value: str) -> None:
    with pytest.raises(ValueError, match="hex"):
        ParamsFingerprint(value)


def test_effect_priority_deny_over_approval_over_allow() -> None:
    assert Effect.strictest(Effect.ALLOW, Effect.REQUIRE_APPROVAL) is Effect.REQUIRE_APPROVAL
    assert Effect.strictest(Effect.REQUIRE_APPROVAL, Effect.DENY, Effect.ALLOW) is Effect.DENY
    assert Effect.strictest(Effect.ALLOW) is Effect.ALLOW


def test_effect_strictest_requires_input() -> None:
    with pytest.raises(ValueError, match="at least one"):
        Effect.strictest()


def test_decision_escalate_never_lowers() -> None:
    denied = Decision.deny("no", rule="r1")
    assert denied.escalate(Effect.REQUIRE_APPROVAL, "irreversible").effect is Effect.DENY

    allowed = Decision(Effect.ALLOW, ("allow-rule",), ())
    raised = allowed.escalate(Effect.REQUIRE_APPROVAL, "irreversible", rule="manifest")
    assert raised.effect is Effect.REQUIRE_APPROVAL
    assert raised.matched_rules == ("allow-rule", "manifest")
    assert raised.reasons == ("irreversible",)


@pytest.mark.parametrize(
    ("score", "level"),
    [
        (0, RiskLevel.LOW),
        (24, RiskLevel.LOW),
        (25, RiskLevel.MEDIUM),
        (49, RiskLevel.MEDIUM),
        (50, RiskLevel.HIGH),
        (74, RiskLevel.HIGH),
        (75, RiskLevel.CRITICAL),
        (100, RiskLevel.CRITICAL),
    ],
)
def test_risk_level_boundaries(score: int, level: RiskLevel) -> None:
    assert RiskLevel.from_score(score) is level
    assert RiskAssessment.of(score).level is level


@pytest.mark.parametrize(("raw", "clamped"), [(-5, 0), (150, 100)])
def test_risk_assessment_clamps(raw: int, clamped: int) -> None:
    assert RiskAssessment.of(raw).score == clamped


def test_risk_assessment_rejects_inconsistent_level() -> None:
    with pytest.raises(ValueError, match="does not match"):
        RiskAssessment(90, RiskLevel.LOW)
