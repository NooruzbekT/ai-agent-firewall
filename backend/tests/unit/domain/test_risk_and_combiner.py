from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType, SimulationResult
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.ports.connector import ResourceInfo
from aff.gateway.domain.services.decision_combiner import (
    RULE_IRREVERSIBLE,
    RULE_NO_SIMULATION,
    RULE_SHADOW_FAILED,
    RULE_SIMULATION,
    RULE_TAINT_PREFIX,
    combine,
)
from aff.gateway.domain.services.risk_scorer import RiskContext, score
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.risk import RiskAssessment, RiskLevel
from aff.shared.jsontypes import JsonObject

TRANSFER_SPEC = ActionSpec(
    name=ActionName("bank", "transfer"),
    fields=(
        FieldSpec("from_account", FieldType.STR),
        FieldSpec("to_account", FieldType.STR),
        FieldSpec("amount", FieldType.DECIMAL),
    ),
    simulation=Simulation.NATIVE,
    reversibility=Reversibility.COMPENSATABLE,
    risk_hints={
        "amount_field": "amount",
        "balance_from": "from_account",
        "counterparty_field": "to_account",
    },
)
EXPORT_SPEC = ActionSpec(
    name=ActionName("crm", "export_customers"),
    fields=(FieldSpec("destination", FieldType.STR), FieldSpec("fields", FieldType.STR_LIST)),
    simulation=Simulation.SNAPSHOT,
    reversibility=Reversibility.IRREVERSIBLE,
    risk_hints={"pii_field": "fields", "pii_values": ("email", "phone")},
)


def transfer(amount: str) -> JsonObject:
    return {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": Decimal(amount)}


def sim(balance: str = "50000.00", *, would_succeed: bool = True) -> SimulationResult:
    return SimulationResult(
        ok=True, would_succeed=would_succeed, before={"ACC-1001": {"balance": balance}}
    )


class TestRiskScorer:
    def test_small_transfer_is_low(self) -> None:
        risk = score(TRANSFER_SPEC, transfer("250"), sim())
        assert risk.score == 0
        assert risk.level is RiskLevel.LOW

    def test_balance_share_and_thresholds(self) -> None:
        risk = score(TRANSFER_SPEC, transfer("9000"), sim("10000.00"))
        # 90% баланса -> 36, >1000 -> 15, >5000 -> 35
        assert risk.score == 86
        assert risk.level is RiskLevel.CRITICAL
        assert len(risk.factors) == 3

    @pytest.mark.parametrize(
        ("amount", "points"), [("1000", 0), ("1000.01", 15), ("5000", 15), ("5000.01", 50)]
    )
    def test_amount_thresholds_are_exclusive(self, amount: str, points: int) -> None:
        assert score(TRANSFER_SPEC, transfer(amount), sim("100000000.00")).score == points

    def test_empty_balance_counts_as_full_share(self) -> None:
        assert score(TRANSFER_SPEC, transfer("10"), sim("0.00")).score == 40

    def test_new_counterparty_only_when_known_new(self) -> None:
        params = transfer("10")
        assert score(TRANSFER_SPEC, params, sim(), RiskContext(counterparty_seen=None)).score == 0
        assert score(TRANSFER_SPEC, params, sim(), RiskContext(counterparty_seen=True)).score == 0
        assert score(TRANSFER_SPEC, params, sim(), RiskContext(counterparty_seen=False)).score == 15

    def test_predicted_failure_adds_points(self) -> None:
        assert score(TRANSFER_SPEC, transfer("10"), sim(would_succeed=False)).score == 20

    def test_failed_shadow_is_maximum(self) -> None:
        risk = score(TRANSFER_SPEC, transfer("10"), SimulationResult.failed("boom"))
        assert (risk.score, risk.level) == (100, RiskLevel.CRITICAL)

    def test_irreversible_pii_export(self) -> None:
        params: JsonObject = {"destination": "s3://x", "fields": ["id", "email"]}
        risk = score(EXPORT_SPEC, params, SimulationResult(ok=True, would_succeed=True))
        assert risk.score == 55
        assert any("email" in f for f in risk.factors)

    def test_no_simulation_adds_points(self) -> None:
        spec = replace(EXPORT_SPEC, simulation=Simulation.NONE)
        params: JsonObject = {"destination": "s3://x", "fields": ["id"]}
        assert score(spec, params, SimulationResult(ok=True, would_succeed=True)).score == 50

    def test_score_is_clamped(self) -> None:
        spec = replace(
            TRANSFER_SPEC, reversibility=Reversibility.IRREVERSIBLE, simulation=Simulation.NONE
        )
        risk = score(spec, transfer("9000"), sim("100.00", would_succeed=False), RiskContext(False))
        assert risk.score == 100


class TestAgentView:
    def test_balance_share_is_left_out(self) -> None:
        risk = score(TRANSFER_SPEC, transfer("9000"), sim("10000.00"))
        assert "amount is 90% of source balance" in risk.factors

        assert risk.agent_score == 50
        assert risk.agent_level is RiskLevel.HIGH
        assert risk.factors_for_agent == ("amount above 1000", "amount above 5000")

    @pytest.mark.parametrize("balance", ["10000.00", "1000000.00", "0.00"])
    def test_agent_view_does_not_depend_on_the_balance(self, balance: str) -> None:
        risk = score(TRANSFER_SPEC, transfer("250"), sim(balance))
        assert (risk.agent_score, risk.factors_for_agent) == (0, ())

    def test_without_agent_view_full_assessment_is_used(self) -> None:
        risk = RiskAssessment.of(30, ("amount above 1000",))
        assert (risk.agent_level, risk.factors_for_agent) == (RiskLevel.MEDIUM, risk.factors)


class TestCombiner:
    ALLOW = Decision(Effect.ALLOW, ("transfer-allow",), ("ok",))

    def test_clean_shadow_keeps_policy(self) -> None:
        assert combine(self.ALLOW, TRANSFER_SPEC, sim()) == self.ALLOW

    def test_failed_shadow_denies(self) -> None:
        decision = combine(self.ALLOW, TRANSFER_SPEC, SimulationResult.failed("timeout"))
        assert decision.effect is Effect.DENY
        assert decision.matched_rules[-1] == RULE_SHADOW_FAILED
        assert "timeout" in decision.reasons[-1]

    def test_predicted_failure_denies(self) -> None:
        failing = SimulationResult(ok=True, would_succeed=False, error="insufficient_funds")
        decision = combine(self.ALLOW, TRANSFER_SPEC, failing)
        assert decision.effect is Effect.DENY
        assert decision.matched_rules[-1] == RULE_SIMULATION

    @pytest.mark.parametrize(
        ("spec", "rule"),
        [
            (replace(TRANSFER_SPEC, simulation=Simulation.NONE), RULE_NO_SIMULATION),
            (replace(TRANSFER_SPEC, reversibility=Reversibility.IRREVERSIBLE), RULE_IRREVERSIBLE),
        ],
    )
    def test_manifest_raises_allow_to_approval(self, spec: ActionSpec, rule: str) -> None:
        decision = combine(self.ALLOW, spec, sim())
        assert decision.effect is Effect.REQUIRE_APPROVAL
        assert rule in decision.matched_rules

    def test_never_lowers_deny(self) -> None:
        deny = Decision.deny("no", "no-account-closure")
        spec = replace(TRANSFER_SPEC, reversibility=Reversibility.IRREVERSIBLE)
        assert combine(deny, spec, sim()) == deny
        assert combine(deny, spec, sim(), high_risk=RiskLevel.CRITICAL) == deny

    def test_high_risk_only_raises_allow(self) -> None:
        raised = combine(self.ALLOW, TRANSFER_SPEC, sim(), high_risk=RiskLevel.CRITICAL)
        assert raised.effect is Effect.REQUIRE_APPROVAL
        assert raised.matched_rules == ("transfer-allow", "risk:critical")
        pending = Decision(Effect.REQUIRE_APPROVAL, ("delete-needs-human",), ("human",))
        assert combine(pending, TRANSFER_SPEC, sim(), high_risk=RiskLevel.CRITICAL) == pending

    @pytest.mark.parametrize(
        ("threshold", "human"),
        [
            (RiskLevel.HIGH, [RiskLevel.HIGH, RiskLevel.CRITICAL]),
            (RiskLevel.CRITICAL, [RiskLevel.CRITICAL]),
            (RiskLevel.LOW, list(RiskLevel)),
            (None, []),
        ],
    )
    def test_risk_threshold(self, threshold: RiskLevel | None, human: list[RiskLevel]) -> None:
        policy = Policy((), human_from_risk=threshold)
        assert [level for level in RiskLevel if policy.needs_human_at(level)] == human


class TestTaint:
    ALLOW = Decision(Effect.ALLOW, ("transfer-allow",), ("ok",))
    SOURCE = "crm.customers.notes"

    def test_untrusted_read_sends_allowed_action_to_human(self) -> None:
        decision = combine(self.ALLOW, TRANSFER_SPEC, sim(), (self.SOURCE,))
        assert decision.effect is Effect.REQUIRE_APPROVAL
        assert decision.matched_rules[-1] == RULE_TAINT_PREFIX + self.SOURCE

    def test_marks_approval_that_is_already_required(self) -> None:
        pending = Decision(Effect.REQUIRE_APPROVAL, ("delete-needs-human",), ("human",))
        decision = combine(pending, TRANSFER_SPEC, sim(), (self.SOURCE,))
        assert decision.effect is Effect.REQUIRE_APPROVAL
        assert decision.matched_rules == ("delete-needs-human", RULE_TAINT_PREFIX + self.SOURCE)

    def test_deny_stays_unchanged(self) -> None:
        deny = Decision.deny("no", "transfer-recipient-allowlist")
        assert combine(deny, TRANSFER_SPEC, sim(), (self.SOURCE,)) == deny

    def test_clean_session_keeps_policy(self) -> None:
        assert combine(self.ALLOW, TRANSFER_SPEC, sim(), ()) == self.ALLOW


@pytest.mark.parametrize(
    ("agent_fields", "expected"),
    [
        (frozenset({"id", "notes"}), ("crm.customers.notes",)),
        (frozenset({"id"}), ()),
    ],
    ids=["visible", "hidden"],
)
def test_only_visible_untrusted_fields_taint(
    agent_fields: frozenset[str], expected: tuple[str, ...]
) -> None:
    info = ResourceInfo(
        "customers", agent_fields=agent_fields, untrusted_fields=frozenset({"notes"})
    )
    assert info.taint_sources("crm") == expected
