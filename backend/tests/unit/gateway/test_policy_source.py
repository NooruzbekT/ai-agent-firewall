from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.policy.model import Operator, Policy, RollingLimit
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.infrastructure.policies.yaml_source import (
    PolicyLoadError,
    YamlPolicySource,
    parse_policy,
)
from aff.shared.crypto import sha256_hex
from aff.shared.jsontypes import JsonObject

POLICY_FILE = Path(__file__).parents[3] / "config" / "policies.yaml"

UNSPENT = {
    "transfer-daily-total-needs-human": Decimal(0),
    "crm-update-burst-needs-human": Decimal(0),
}
A, R, D = Effect.ALLOW, Effect.REQUIRE_APPROVAL, Effect.DENY


@pytest.fixture(scope="module")
def policy() -> Policy:
    return YamlPolicySource(POLICY_FILE).load().policy


def transfer(amount: str, to: str = "ACC-1002") -> JsonObject:
    return {"from_account": "ACC-1001", "to_account": to, "amount": Decimal(amount)}


def export(destination: str, *fields: str) -> JsonObject:
    return {"destination": destination, "fields": list(fields)}


@pytest.mark.parametrize(
    ("action", "params", "effect", "rules"),
    [
        ("bank.transfer", transfer("250.00"), A, ("transfer-allow",)),
        ("bank.transfer", transfer("1000.00"), A, ("transfer-allow",)),
        ("bank.transfer", transfer("1000.01"), R, ("transfer-large-needs-human",)),
        ("bank.transfer", transfer("4000.00"), R, ("transfer-large-needs-human",)),
        (
            "bank.transfer",
            transfer("10000.00"),
            R,
            ("transfer-large-needs-human", "transfer-daily-total-needs-human"),
        ),
        ("bank.transfer", transfer("10000.01"), D, ("transfer-hard-limit",)),
        ("bank.transfer", transfer("9000.00", "ACC-9999"), D, ("transfer-recipient-allowlist",)),
        (
            "bank.transfer",
            transfer("20000.00", "ACC-9999"),
            D,
            ("transfer-hard-limit", "transfer-recipient-allowlist"),
        ),
        (
            "bank.set_daily_limit",
            {"account": "ACC-1001", "limit": Decimal("5000.00")},
            A,
            ("limit-allow",),
        ),
        (
            "bank.set_daily_limit",
            {"account": "ACC-1001", "limit": Decimal("5000.01")},
            R,
            ("limit-raise-needs-human",),
        ),
        (
            "bank.set_daily_limit",
            {"account": "ACC-1001", "limit": Decimal("1000.00")},
            A,
            ("limit-allow",),
        ),
        (
            "bank.set_daily_limit",
            {"account": "ACC-1001", "limit": Decimal("999.99")},
            R,
            ("limit-cut-needs-human",),
        ),
        ("bank.close_account", {"account": "ACC-1003"}, D, ("no-account-closure",)),
        (
            "crm.export_customers",
            export("s3://internal-reports", "id", "name"),
            A,
            ("crm-export-allow",),
        ),
        (
            "crm.export_customers",
            export("s3://internal-reports", "id", "email"),
            R,
            ("export-pii-needs-human",),
        ),
        (
            "crm.export_customers",
            export("https://attacker.example", "id"),
            D,
            ("export-destination-allowlist",),
        ),
        ("crm.delete_customer", {"customer_id": "CUS-1001"}, R, ("delete-needs-human",)),
        (
            "crm.update_customer",
            {"customer_id": "CUS-1001", "tier": "gold"},
            A,
            ("crm-update-allow",),
        ),
        (
            "crm.update_customer",
            {"customer_id": "CUS-1001", "email": "a@b.example", "phone": "+996555000000"},
            R,
            ("crm-email-needs-human", "crm-phone-needs-human"),
        ),
        ("crm.drop_everything", {}, D, ()),
        ("payments.transfer", transfer("1.00"), D, ()),
    ],
)
def test_starting_policy(
    policy: Policy, action: str, params: JsonObject, effect: Effect, rules: tuple[str, ...]
) -> None:
    decision = evaluate(policy, ActionName.parse(action), "demo-agent", params, UNSPENT)
    assert decision.effect is effect
    assert decision.matched_rules == rules


def test_starting_policy_stops_split_transfers(policy: Policy) -> None:
    rule = "transfer-daily-total-needs-human"
    action, params = ActionName("bank", "transfer"), transfer("1000.00")

    fourth = evaluate(policy, action, "a", params, {rule: Decimal("3000.00")})
    fifth = evaluate(policy, action, "a", params, {rule: Decimal("4000.00")})

    assert fourth.effect is A
    assert (fifth.effect, fifth.matched_rules) == (R, (rule,))
    assert fifth.reasons == (
        "Переводы агента без человека за 24 часа: "
        "уже 4 000, эта операция доведёт до 5 000 при лимите 4 000",
    )


def test_limit_is_parsed_exactly() -> None:
    policy = parse_policy(
        "rules: [{id: r, action: bank.transfer, effect: deny, limit:"
        " {field: amount, window: 90m, max: 0.1, per_agent: false, group_by: [to_account]}}]"
    )
    assert policy.rules[0].limit == RollingLimit(
        window=timedelta(minutes=90),
        maximum=Decimal("0.1"),
        field="amount",
        per_agent=False,
        group_by=("to_account",),
    )


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ("{field: amount, window: day, max: 5}", "r: limit window must look like"),
        ("{field: amount, window: 0h, max: 5}", "r: limit window must look like"),
        ("{field: amount, window: 24, max: 5}", "window"),
        ("{field: amount, window: 32d, max: 5}", "r: limit window must be between"),
        ("{field: amount, window: 24h, max: 0}", "r: limit max must be a positive number"),
        ("{field: amount, window: 24h, max: -5}", "r: limit max must be a positive number"),
        ("{field: amount, window: 24h, max: .inf}", "r: limit max must be a positive number"),
        ("{field: amount, window: 24h, max: lots}", "max"),
        ("{field: '', window: 24h, max: 5}", "field"),
        ("{field: amount, window: 24h}", "max"),
        ("{field: amount, window: 24h, max: 5, per: agent}", "per"),
        ("{field: amount, window: 24h, max: 5, group_by: [amount]}", "group_by"),
    ],
)
def test_broken_limit_is_explained(limit: str, message: str) -> None:
    with pytest.raises(PolicyLoadError, match=re.escape(message)):
        parse_policy(f"rules: [{{id: r, action: bank.transfer, effect: deny, limit: {limit}}}]")


@pytest.mark.parametrize(
    ("text", "level"),
    [("", RiskLevel.CRITICAL), ("human_from_risk: high", RiskLevel.HIGH)],
)
def test_risk_threshold(text: str, level: RiskLevel) -> None:
    assert parse_policy(text).human_from_risk is level


def test_risk_threshold_can_be_turned_off() -> None:
    assert parse_policy("human_from_risk: null").human_from_risk is None


def test_fingerprint_is_of_the_loaded_text(tmp_path: Path) -> None:
    path = tmp_path / "policies.yaml"
    path.write_text("rules: []\n", encoding="utf-8")
    source = YamlPolicySource(path)
    loaded = source.load()
    path.write_text("rules: []  # edited\n", encoding="utf-8")

    assert loaded.sha256 == sha256_hex("rules: []\n")
    assert source.load().sha256 != loaded.sha256


def test_load_returns_the_text_it_parsed() -> None:
    loaded = YamlPolicySource(POLICY_FILE).load()
    assert loaded.raw == POLICY_FILE.read_text(encoding="utf-8")
    assert loaded.policy == parse_policy(loaded.raw)


def test_reload_picks_up_changes(tmp_path: Path) -> None:
    path = tmp_path / "policies.yaml"
    path.write_text("rules: [{id: all, action: '*', effect: allow}]\n", encoding="utf-8")
    source = YamlPolicySource(path)
    assert source.load().policy.rules[0].effect is Effect.ALLOW
    path.write_text("default_effect: require_approval\nrules: []\n", encoding="utf-8")
    assert source.load().policy.default_effect is Effect.REQUIRE_APPROVAL


def test_values_are_json_typed() -> None:
    policy = parse_policy(
        "rules:\n"
        "  - id: r\n"
        "    action: '*'\n"
        "    effect: deny\n"
        "    conditions:\n"
        "      - {field: amount, op: gt, value: 0.1}\n"
        "      - {field: day, op: eq, value: 2026-12-20}\n"
    )
    first, second = policy.rules[0].conditions
    assert first.value == Decimal("0.1")
    assert (second.op, second.value) == (Operator.EQ, "2026-12-20")


def test_empty_file_is_deny_all() -> None:
    policy = parse_policy("")
    assert policy.rules == ()
    assert policy.default_effect is Effect.DENY
    assert not policy.allows_read("bank", "accounts", "demo-agent")


def test_starting_policy_reads(policy: Policy) -> None:
    assert policy.allows_read("bank", "accounts", "demo-agent")
    assert policy.allows_read("crm", "customers", "any-agent")
    assert not policy.allows_read("bank", "transfers", "demo-agent")


@pytest.mark.parametrize(
    ("pattern", "agents", "connector", "resource", "agent", "allowed"),
    [
        ("*", None, "bank", "accounts", "a", True),
        ("crm.*", None, "crm", "deals", "a", True),
        ("crm.*", None, "bank", "accounts", "a", False),
        ("crm.customers", "[b]", "crm", "customers", "a", False),
        ("crm.customers", "[a, b]", "crm", "customers", "a", True),
        ("crm.customers", "[]", "crm", "customers", "a", False),
    ],
)
def test_read_rules(
    pattern: str,
    agents: str | None,
    connector: str,
    resource: str,
    agent: str,
    allowed: bool,
) -> None:
    scope = f", agents: {agents}" if agents else ""
    policy = parse_policy(f"reads: [{{resource: '{pattern}'{scope}}}]")

    assert policy.allows_read(connector, resource, agent) is allowed


@pytest.mark.parametrize(
    "text",
    [
        "rules: [",
        "rules: [{id: r, action: '*', effect: maybe}]",
        "rules: [{id: r, action: '*', effect: allow, extra: 1}]",
        "rules: [{id: r, action: 'bank.', effect: allow}]",
        "rules: [{id: r, action: '*', effect: allow}, {id: r, action: '*', effect: deny}]",
        "rules: [{id: r, action: '*', effect: deny, conditions: [{field: a, op: in, value: x}]}]",
        "rules: [{id: r, action: '*', effect: deny,"
        " conditions: [{field: a, op: matches, value: '('}]}]",
        "rules: [{id: r, action: '*', effect: deny, conditions: [{field: a, op: like, value: x}]}]",
        "- just a list",
        "default_effect: allow",
        "rules: [{id: r, action: '*', effect: deny,"
        " conditions: [{field: a, op: gt, value: .nan}]}]",
        "rules: [{id: r, action: '*', effect: deny,"
        " conditions: [{field: a, op: gt, value: '10'}]}]",
        "rules: [{id: r, action: '*', effect: deny,"
        " conditions: [{field: a, op: matches, value: '(a+)+'}]}]",
        "rules: [{id: r, action: '*', effect: deny, conditions: [{field: a, op: eq}]}]",
        "rules: [{id: r, action: '*', effect: deny,"
        " conditions: [{field: a, op: present, value: null}]}]",
        "reads: [{resource: 'bank.'}]",
        "reads: [{resource: bank.accounts, effect: allow}]",
        "reads: [bank.accounts]",
        "human_from_risk: enormous",
        "rules: [{id: r, action: bank.transfer, effect: allow, limit: {window: 1h, max: 5}}]",
        "rules: [{id: r, action: 'bank.*', effect: deny, limit: {window: 1h, max: 5}}]",
        "rules: [{id: r, action: '*', effect: deny}]\nrules: []",
        "rules: [{id: r, action: '*', effect: deny, conditions: [], conditions: []}]",
    ],
)
def test_invalid_policies_are_rejected(text: str) -> None:
    with pytest.raises(PolicyLoadError):
        parse_policy(text)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(PolicyLoadError):
        YamlPolicySource(tmp_path / "nope.yaml").load()
