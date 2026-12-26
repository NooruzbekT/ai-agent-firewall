from __future__ import annotations

import pytest

from aff.gateway.domain import errors
from aff.gateway.domain.connectors import (
    ActionSpec,
    FieldSpec,
    FieldType,
    SimulationResult,
)
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import DomainError, ErrorCode
from aff.gateway.domain.policy.model import Condition, Operator, Policy, Rule
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation


def _error_classes() -> list[type[DomainError]]:
    return [
        obj
        for obj in vars(errors).values()
        if isinstance(obj, type) and issubclass(obj, DomainError) and obj is not DomainError
    ]


def test_every_error_code_has_exactly_one_class() -> None:
    codes = [cls.code for cls in _error_classes()]
    assert sorted(codes) == sorted(ErrorCode)


def test_domain_error_carries_code_message_details() -> None:
    err = errors.ParamsMismatchError(details={"intent_id": "int_1"})
    assert err.code == "params_mismatch"
    assert err.message == "Parameters differ from the approved intent"
    assert err.details == {"intent_id": "int_1"}


def test_all_mandatory_audit_events_defined() -> None:
    mandatory = {
        "agent_request", "auth_failed", "policy_evaluated", "shadow_executed", "intent_denied",
        "approval_requested", "approval_granted", "approval_rejected", "approval_expired",
        "token_issued", "token_rejected", "token_reuse_attempt", "params_mismatch",
        "token_revoked", "operation_executed", "operation_failed", "rollback_requested",
        "rollback_completed", "rollback_failed", "bypass_attempt_blocked", "shadow_failed",
        "operation_unknown", "connector_unavailable", "policy_reloaded",
    }  # fmt: skip
    extensions = {
        "operation_started", "intent_expired", "chaos_changed", "demo_reset", "policy_changed",
        "intent_cancelled", "preview_changed",
    }  # fmt: skip
    assert {str(e) for e in AuditEventType} == mandatory | extensions


def make_spec(
    *fields: FieldSpec, reversibility: Reversibility = Reversibility.IRREVERSIBLE
) -> ActionSpec:
    return ActionSpec(ActionName("bank", "close_account"), fields, Simulation.NATIVE, reversibility)


def test_action_spec_lookup() -> None:
    spec = make_spec(FieldSpec("account", FieldType.STR))
    assert spec.connector == "bank"
    assert spec.is_irreversible
    assert spec.get_field("account") is not None
    assert spec.get_field("missing") is None


def test_action_spec_rejects_duplicate_fields() -> None:
    with pytest.raises(ValueError, match="duplicate field"):
        make_spec(FieldSpec("a", FieldType.STR), FieldSpec("a", FieldType.INT))


def test_failed_simulation_never_succeeds() -> None:
    result = SimulationResult.failed("timeout")
    assert (result.ok, result.would_succeed, result.error) == (False, False, "timeout")


def test_rule_targets_action_and_agent() -> None:
    rule = Rule("r1", "crm.*", Effect.REQUIRE_APPROVAL, agents=("agent-a",))
    assert rule.targets(ActionName("crm", "delete_customer"), "agent-a")
    assert not rule.targets(ActionName("crm", "delete_customer"), "agent-b")
    assert not rule.targets(ActionName("bank", "transfer"), "agent-a")


def test_rule_without_agents_applies_to_all() -> None:
    rule = Rule("r1", "*", Effect.DENY, conditions=(Condition("amount", Operator.GT, 10000),))
    assert rule.targets(ActionName("bank", "transfer"), "anyone")


@pytest.mark.parametrize("pattern", ["bank", "*.transfer", "Bank.*", ""])
def test_rule_rejects_bad_pattern(pattern: str) -> None:
    with pytest.raises(ValueError, match="invalid action pattern"):
        Rule("r1", pattern, Effect.ALLOW)


def test_policy_rejects_duplicate_rule_ids() -> None:
    with pytest.raises(ValueError, match="duplicate rule ids: r1"):
        Policy((Rule("r1", "*", Effect.ALLOW), Rule("r1", "*", Effect.DENY)))


def test_policy_default_is_deny() -> None:
    assert Policy(()).default_effect is Effect.DENY
