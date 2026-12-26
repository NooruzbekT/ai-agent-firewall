from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.policy.lint import schema_warnings
from aff.gateway.infrastructure.connectors.manifest import (
    ManifestError,
    load_manifest,
    load_manifests,
    parse_field,
    parse_manifest,
)
from aff.gateway.infrastructure.connectors.schema_builder import PydanticParamsValidator
from aff.gateway.infrastructure.policies.yaml_source import parse_policy

CONFIG = Path(__file__).parents[3] / "config"


def generic(**http: Any) -> dict[str, Any]:
    action: dict[str, Any] = {
        "schema": {"customer_id": "str", "tier": "enum(a|b)?"},
        "simulation": "snapshot",
        "reversibility": "compensatable",
        "http": {
            "request": {"method": "PATCH", "path": "/c/{customer_id}", "body": ["tier"]},
            "snapshot": {"path": "/c/{customer_id}", "key": "customer_id"},
            "after": {"merge": ["tier"]},
            "compensation": {"method": "PATCH", "path": "/c/{customer_id}"},
            **http,
        },
    }
    return {
        "connector": "crm",
        "base_url_env": "CRM_BASE_URL",
        "auth": {"type": "bearer", "secret_env": "CRM_API_KEY"},
        "actions": {"update": action},
    }


class TestEnumFields:
    def test_parse(self) -> None:
        enum = parse_field("tier", "enum(standard|gold)?")
        assert (enum.type, enum.choices, enum.required) == (
            FieldType.ENUM,
            ("standard", "gold"),
            False,
        )
        listed = parse_field("fields", "list[enum(id|email)]")
        assert (listed.type, listed.choices) == (FieldType.ENUM_LIST, ("id", "email"))

    @pytest.mark.parametrize("expr", ["enum()", "enum(a|a)", "enum(a)>1", "list[enum(a|)]"])
    def test_rejected(self, expr: str) -> None:
        with pytest.raises(ManifestError):
            parse_field("f", expr)

    def test_choices_go_with_enum_types_only(self) -> None:
        with pytest.raises(ValueError, match="choices"):
            FieldSpec("f", FieldType.STR, choices=("a",))
        with pytest.raises(ValueError, match="choices"):
            FieldSpec("f", FieldType.ENUM)

    def test_validation_and_json_schema(self) -> None:
        manifest = load_manifest(CONFIG / "connectors" / "crm.yaml")
        specs = {s.name.action: s for s in manifest.specs}
        validator = PydanticParamsValidator()

        export = specs["export_customers"]
        params = validator.validate(export, {"destination": " s3://x ", "fields": ["id", "email"]})
        assert params == {"destination": "s3://x", "fields": ["id", "email"]}
        with pytest.raises(InvalidParamsError):
            validator.validate(export, {"destination": "s3://x", "fields": ["password"]})
        with pytest.raises(InvalidParamsError):
            validator.validate(specs["update_customer"], {"customer_id": "C", "tier": "diamond"})

        schema: Any = validator.json_schema(export)
        assert schema["properties"]["fields"]["items"]["enum"] == [
            "id",
            "name",
            "email",
            "phone",
            "tier",
            "notes",
        ]
        assert set(schema["required"]) == {"destination", "fields"}
        update: Any = validator.json_schema(specs["update_customer"])
        tier = update["properties"]["tier"]
        assert {"type": "string", "enum": ["standard", "gold", "platinum"]} in tier["anyOf"]


class TestNumberBounds:
    @pytest.mark.parametrize("expr", ["int>1.5", "int<=0.1"])
    def test_int_bound_must_be_integer(self, expr: str) -> None:
        with pytest.raises(ManifestError, match="integer"):
            parse_field("n", expr)

    def test_bounds_reach_json_schema_as_numbers(self) -> None:
        manifest = load_manifest(CONFIG / "connectors" / "bank.yaml")
        transfer = next(s for s in manifest.specs if s.name.action == "transfer")
        schema: Any = PydanticParamsValidator().json_schema(transfer)
        amount = schema["properties"]["amount"]
        assert amount["exclusiveMinimum"] == 0
        assert not isinstance(amount["exclusiveMinimum"], str)


class TestHttpMapping:
    def test_crm_manifest_is_generic(self) -> None:
        manifest = load_manifest(CONFIG / "connectors" / "crm.yaml")
        assert manifest.is_generic
        assert manifest.demo_controls
        assert set(manifest.http) == {"update_customer", "delete_customer", "export_customers"}

    def test_bank_manifest_is_code_connector(self) -> None:
        manifest = load_manifest(CONFIG / "connectors" / "bank.yaml")
        assert not manifest.is_generic

    def test_valid(self) -> None:
        assert parse_manifest(generic()).is_generic

    @pytest.mark.parametrize(
        "http",
        [
            {"request": {"method": "PATCH", "path": "/c/{tier}"}},
            {"request": {"method": "PATCH", "path": "/c/{missing}"}},
            {"request": {"method": "PATCH", "path": "/c/{customer_id"}},
            {"request": {"method": "PATCH", "path": "c/{customer_id}"}},
            {"request": {"method": "TRACE", "path": "/c"}},
            {"request": {"method": "PATCH", "path": "/c", "body": ["missing"]}},
            {"snapshot": {"path": "/c", "key": "missing"}},
            {"after": {}},
            {"after": {"merge": ["tier"], "set": {"deleted": True}}},
            {"after": {"merge": ["missing"]}},
            {"after": {"summary": {"n": "$sum(items)"}}},
            {"after": {"summary": {"n": "$param(missing)"}}},
            {"compensation": None},
            {"compensation": {"method": "PATCH", "path": "/c", "body_from": "request.x"}},
            {"unknown": True},
        ],
    )
    def test_invalid(self, http: dict[str, Any]) -> None:
        with pytest.raises(ManifestError):
            parse_manifest(generic(**http))

    def test_snapshot_key_must_be_required(self) -> None:
        with pytest.raises(ManifestError, match="required"):
            parse_manifest(generic(snapshot={"path": "/c/{customer_id}", "key": "tier"}))

    def test_generic_actions_cannot_claim_native_dry_run(self) -> None:
        data = generic()
        data["actions"]["update"]["simulation"] = "native"
        with pytest.raises(ManifestError, match="snapshot or not at all"):
            parse_manifest(data)

    def test_compensation_forbidden_for_irreversible(self) -> None:
        data = generic()
        data["actions"]["update"]["reversibility"] = "irreversible"
        with pytest.raises(ManifestError, match="compensation"):
            parse_manifest(data)

    def test_all_or_none_actions_have_http(self) -> None:
        data = generic()
        data["actions"]["other"] = {
            "schema": {"customer_id": "str"},
            "simulation": "none",
            "reversibility": "irreversible",
        }
        with pytest.raises(ManifestError, match="every action"):
            parse_manifest(data)

    def test_resources(self) -> None:
        data = generic()
        data["resources"] = {
            "customers": {"path": "/customers?active=true", "description": "Клиенты"}
        }
        (name, resource), *_ = parse_manifest(data).resources.items()
        assert (name, resource.path, resource.description) == (
            "customers",
            "/customers?active=true",
            "Клиенты",
        )

    @pytest.mark.parametrize(
        "resources",
        [
            {"customers": {"path": "/customers/{id}"}},
            {"customers": {"path": "customers"}},
            {"Customers": {"path": "/customers"}},
            {"customers": {"path": "/customers", "method": "DELETE"}},
            {"customers": {"path": "/customers", "agent_fields": ["Email"]}},
        ],
    )
    def test_invalid_resources(self, resources: dict[str, Any]) -> None:
        data = generic()
        data["resources"] = resources
        with pytest.raises(ManifestError):
            parse_manifest(data)

    def test_resource_agent_fields(self) -> None:
        data = generic()
        data["resources"] = {"customers": {"path": "/customers", "agent_fields": ["id", "tier"]}}
        assert parse_manifest(data).resources["customers"].agent_fields == ["id", "tier"]

    def test_load_manifests_rejects_duplicates(self, tmp_path: Path) -> None:
        text = (CONFIG / "connectors" / "crm.yaml").read_text(encoding="utf-8")
        (tmp_path / "a.yaml").write_text(text, encoding="utf-8")
        assert [m.name for m in load_manifests(tmp_path)] == ["crm"]
        (tmp_path / "b.yaml").write_text(text, encoding="utf-8")
        with pytest.raises(ManifestError, match="duplicate"):
            load_manifests(tmp_path)

    def test_repeated_key_is_rejected(self, tmp_path: Path) -> None:
        text = (CONFIG / "connectors" / "crm.yaml").read_text(encoding="utf-8")
        path = tmp_path / "crm.yaml"
        path.write_text(f"{text}\nactions: {{}}\n", encoding="utf-8")
        with pytest.raises(ManifestError, match="duplicate key 'actions'"):
            load_manifest(path)


class TestPolicyLint:
    def specs(self) -> tuple[ActionSpec, ...]:
        manifests = load_manifests(CONFIG / "connectors")
        return tuple(s for m in manifests for s in m.specs)

    def test_shipped_policies_are_clean(self) -> None:
        policy = parse_policy((CONFIG / "policies.yaml").read_text(encoding="utf-8"))
        assert schema_warnings(policy, self.specs()) == ()

    def test_flags_optional_and_partly_known_fields(self) -> None:
        policy = parse_policy(
            """
default_effect: deny
rules:
  - id: memo-rule
    action: bank.transfer
    effect: deny
    conditions: [{field: memo, op: matches, value: "x"}]
  - id: memo-given
    action: bank.transfer
    effect: deny
    conditions: [{field: memo, op: present}]
  - id: mask-rule
    action: "bank.*"
    effect: deny
    conditions: [{field: amount, op: gt, value: 1}]
"""
        )
        warnings = schema_warnings(policy, self.specs())
        assert any("memo-rule" in w and "optional" in w for w in warnings)
        assert not any("memo-given" in w for w in warnings)
        assert sum("mask-rule" in w and "not in" in w for w in warnings) == 2

    def test_flags_value_type_mismatch(self) -> None:
        policy = parse_policy(
            """
default_effect: deny
rules:
  - id: quoted-amount
    action: bank.transfer
    effect: deny
    conditions: [{field: amount, op: eq, value: "9000.00"}]
  - id: mixed-list
    action: bank.transfer
    effect: deny
    conditions: [{field: to_account, op: not_in, value: [ACC-1001, 1002]}]
  - id: list-field-in
    action: crm.export_customers
    effect: deny
    conditions: [{field: fields, op: in, value: [email]}]
  - id: regex-on-number
    action: bank.transfer
    effect: deny
    conditions: [{field: amount, op: matches, value: "9.*"}]
  - id: fine
    action: crm.export_customers
    effect: deny
    conditions: [{field: fields, op: contains_any, value: [email]}]
"""
        )
        warnings = schema_warnings(policy, self.specs())
        flagged = {w.split(":", 1)[0] for w in warnings if "does not fit" in w}
        assert flagged == {
            "rule quoted-amount",
            "rule mixed-list",
            "rule list-field-in",
            "rule regex-on-number",
        }
