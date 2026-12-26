from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.infrastructure.connectors.manifest import (
    ManifestError,
    load_manifest,
    parse_field,
    parse_manifest,
)
from aff.gateway.infrastructure.connectors.schema_builder import PydanticParamsValidator
from aff.shared.jsontypes import JsonObject

CONFIG = Path(__file__).parents[3] / "config" / "connectors"


def minimal(**action: object) -> dict[str, object]:
    return {
        "connector": "bank",
        "base_url_env": "BANK_BASE_URL",
        "auth": {"type": "bearer", "secret_env": "BANK_API_KEY"},
        "actions": {
            "transfer": {
                "schema": {"amount": "decimal>0"},
                "simulation": "native",
                "reversibility": "compensatable",
                **action,
            }
        },
    }


class TestParseField:
    @pytest.mark.parametrize(
        ("expr", "type_", "required"),
        [
            ("str", FieldType.STR, True),
            ("str?", FieldType.STR, False),
            ("int", FieldType.INT, True),
            ("bool?", FieldType.BOOL, False),
            ("list[str]", FieldType.STR_LIST, True),
            ("decimal >= 0", FieldType.DECIMAL, True),
            ("email?", FieldType.EMAIL, False),
            ("phone", FieldType.PHONE, True),
        ],
    )
    def test_types(self, expr: str, type_: FieldType, required: bool) -> None:
        field = parse_field("f", expr)
        assert (field.type, field.required) == (type_, required)

    def test_bounds(self) -> None:
        assert parse_field("a", "decimal>0").gt == Decimal(0)
        assert parse_field("a", "decimal>=0.5").gte == Decimal("0.5")
        assert parse_field("a", "int<10").lt == Decimal(10)
        assert parse_field("a", "int<=-1?").lte == Decimal(-1)

    @pytest.mark.parametrize("expr", ["float", "str>3", "decimal>", "decimal>x", "list[int]", ""])
    def test_rejected(self, expr: str) -> None:
        with pytest.raises(ManifestError):
            parse_field("f", expr)


class TestManifest:
    def test_bank_manifest(self) -> None:
        manifest = load_manifest(CONFIG / "bank.yaml")
        specs = {s.name.action: s for s in manifest.specs}
        assert manifest.name == "bank"
        assert manifest.base_url_env == "BANK_BASE_URL"
        assert set(specs) == {"transfer", "set_daily_limit", "close_account"}
        assert specs["close_account"].reversibility is Reversibility.IRREVERSIBLE
        assert specs["transfer"].hint("balance_from") == "from_account"
        memo = specs["transfer"].get_field("memo")
        assert memo is not None
        assert not memo.required
        assert all(s.agent_fields == frozenset() for s in specs.values())

    def test_crm_manifest(self) -> None:
        manifest = load_manifest(CONFIG / "crm.yaml")
        specs = {s.name.action: s for s in manifest.specs}
        assert all(s.simulation is Simulation.SNAPSHOT for s in specs.values())
        assert specs["export_customers"].hint_list("pii_values") == ("email", "phone")
        assert specs["update_customer"].agent_fields == {"id", "tier", "deleted_at", "updated_at"}
        assert not {"name", "email", "phone", "notes"} & specs["delete_customer"].agent_fields

    @pytest.mark.parametrize(
        "data",
        [
            minimal(simulation="maybe"),
            minimal(extra=True),
            minimal(schema={"Amount": "decimal"}),
            {**minimal(), "connector": "Bank!"},
            {**minimal(), "actions": {}},
            {**minimal(), "actions": {"Bad-Name": minimal()["actions"]["transfer"]}},  # type: ignore[index]
            {**minimal(), "auth": {"type": "oauth", "secret_env": "X"}},
            "not a mapping",
            minimal(risk_hints={"amount_feild": "amount"}),
            minimal(risk_hints={"amount_field": "sum"}),
            minimal(risk_hints={"amount_field": ["amount"]}),
            minimal(risk_hints={"pii_values": "email"}),
            minimal(agent_fields=["Balance"]),
            minimal(agent_fields="balance"),
        ],
    )
    def test_invalid(self, data: object) -> None:
        with pytest.raises(ManifestError):
            parse_manifest(data)

    def test_unreadable_file(self, tmp_path: Path) -> None:
        bad = tmp_path / "m.yaml"
        bad.write_text("actions: [", encoding="utf-8")
        with pytest.raises(ManifestError):
            load_manifest(bad)
        with pytest.raises(ManifestError):
            load_manifest(tmp_path / "missing.yaml")


SPECS = {
    str(s.name): s
    for s in (*load_manifest(CONFIG / "bank.yaml").specs, *load_manifest(CONFIG / "crm.yaml").specs)
}
VALIDATOR = PydanticParamsValidator()


def validate(action: str, raw: dict[str, object]) -> JsonObject:
    return VALIDATOR.validate(SPECS[action], raw)


class TestParamsValidator:
    @pytest.mark.parametrize("item", ["ok\u202e", "\x01", "a\u200bb", "a\u3164"])
    def test_rejects_invisible_chars_in_list_items(self, item: str) -> None:
        spec = ActionSpec(
            name=ActionName("svc", "tag"),
            fields=(FieldSpec("tags", FieldType.STR_LIST),),
            simulation=Simulation.NONE,
            reversibility=Reversibility.COMPENSATABLE,
        )
        with pytest.raises(InvalidParamsError) as exc_info:
            PydanticParamsValidator().validate(spec, {"tags": ["fine", item]})
        errors = exc_info.value.details["errors"]
        assert isinstance(errors, list)
        assert {e["field"] for e in errors} == {"tags.1"}

    def test_normalizes(self) -> None:
        result = validate(
            "bank.transfer", {"from_account": " ACC-1001 ", "to_account": "ACC-1002", "amount": 250}
        )
        assert result == {
            "from_account": "ACC-1001",
            "to_account": "ACC-1002",
            "amount": Decimal("250.00"),
        }

    def test_optional_fields_are_dropped_when_absent(self) -> None:
        result = validate("crm.update_customer", {"customer_id": "CUS-1001", "tier": "gold"})
        assert result == {"customer_id": "CUS-1001", "tier": "gold"}

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("email", "notanemail"),
            ("email", "a@b"),
            ("email", "a" * 250 + "@b.kg"),
            ("phone", "call me"),
            ("phone", "123"),
        ],
    )
    def test_contacts_have_a_format(self, field: str, value: str) -> None:
        with pytest.raises(InvalidParamsError) as exc_info:
            validate("crm.update_customer", {"customer_id": "CUS-1001", field: value})
        assert exc_info.value.details["errors"][0]["field"] == field  # type: ignore[index]

    def test_contacts_are_accepted_and_described(self) -> None:
        contacts = {"email": "new@example.com", "phone": "+996 (555) 12-34-56"}
        raw: dict[str, object] = {"customer_id": "CUS-1001", **contacts}
        assert validate("crm.update_customer", raw) == raw
        schema = str(VALIDATOR.json_schema(SPECS["crm.update_customer"]))
        assert schema.count("'pattern'") == 2

    def test_enum_list_items_are_unique(self) -> None:
        raw: dict[str, object] = {"destination": "s3://x", "fields": ["email", "id", "email"]}
        with pytest.raises(InvalidParamsError):
            validate("crm.export_customers", raw)
        schema = VALIDATOR.json_schema(SPECS["crm.export_customers"])
        assert schema["properties"]["fields"]["uniqueItems"] is True  # type: ignore[index,call-overload]

    def test_list_field(self) -> None:
        result = validate("crm.export_customers", {"destination": "s3://x", "fields": [" id "]})
        assert result == {"destination": "s3://x", "fields": ["id"]}

    @pytest.mark.parametrize(
        ("action", "raw", "field"),
        [
            ("bank.transfer", {"from_account": "A", "to_account": "B", "amount": "0"}, "amount"),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1.001"},
                "amount",
            ),
            ("bank.transfer", {"from_account": "A", "to_account": "B", "amount": True}, "amount"),
            ("bank.transfer", {"from_account": "A", "amount": "1"}, "to_account"),
            (
                "bank.transfer",
                {"from_account": " ", "to_account": "B", "amount": "1"},
                "from_account",
            ),
            ("bank.transfer", {"from_account": "A", "to_account": "B", "amount": "1", "x": 1}, "x"),
            ("bank.set_daily_limit", {"account": "A", "limit": "-1"}, "limit"),
            ("bank.close_account", {"account": 1001}, "account"),
            ("crm.export_customers", {"destination": "s", "fields": []}, "fields"),
            ("crm.export_customers", {"destination": "s", "fields": "email"}, "fields"),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1", "memo": "a\x01b"},
                "memo",
            ),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B\u202e", "amount": "1"},
                "to_account",
            ),
            (
                "bank.transfer",
                {"from_account": "A\u200b", "to_account": "B", "amount": "1"},
                "from_account",
            ),
            ("crm.update_customer", {"customer_id": "C", "phone": "1\n2"}, "phone"),
            ("crm.export_customers", {"destination": "s\x7f", "fields": ["id"]}, "destination"),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1", "memo": "a\u3164b"},
                "memo",
            ),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1", "memo": "a\u034fb"},
                "memo",
            ),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1", "memo": "a\u2800b"},
                "memo",
            ),
            (
                "bank.transfer",
                {"from_account": "A", "to_account": "B", "amount": "1", "memo": "a\ufe0fb"},
                "memo",
            ),
        ],
        ids=lambda v: repr(v)[:40] if isinstance(v, str) else None,
    )
    def test_rejects(self, action: str, raw: dict[str, object], field: str) -> None:
        with pytest.raises(InvalidParamsError) as exc_info:
            validate(action, raw)
        errors = exc_info.value.details["errors"]
        assert isinstance(errors, list)
        assert field in {e["field"] for e in errors}
        assert exc_info.value.details["action"] == action
