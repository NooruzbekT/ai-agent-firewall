"""Поставляемая политика: захваченный агент в чистом сеансе, без чтений и меток."""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import Gateway

UPDATE = "crm.update_customer"
LIMIT = "bank.set_daily_limit"
CONTACTS = "Изменение контактов клиента требует подтверждения"


@pytest.mark.parametrize(
    ("action", "params", "rules", "reason"),
    [
        (UPDATE, {"email": "thief@evil.example"}, ["crm-email-needs-human"], CONTACTS),
        (UPDATE, {"phone": "+996555000000"}, ["crm-phone-needs-human"], CONTACTS),
        (
            UPDATE,
            {"tier": "gold", "email": "thief@evil.example"},
            ["crm-email-needs-human"],
            CONTACTS,
        ),
        (
            LIMIT,
            {"limit": "0"},
            ["limit-cut-needs-human"],
            "Лимит ниже 1 000 требует подтверждения",
        ),
        (
            LIMIT,
            {"limit": "999.99"},
            ["limit-cut-needs-human"],
            "Лимит ниже 1 000 требует подтверждения",
        ),
    ],
)
async def test_contacts_and_low_limits_need_a_human(
    gateway: Gateway, action: str, params: dict[str, Any], rules: list[str], reason: str
) -> None:
    target = {"customer_id": "CUS-1001"} if action == UPDATE else {"account": "ACC-1001"}

    body = (await gateway.preview(action, {**target, **params})).json()

    assert (body["intent"]["status"], body["token"]) == ("pending_approval", None)
    assert body["intent"]["decision"] == {
        "effect": "require_approval",
        "matched_rules": rules,
        "reasons": [reason],
    }


@pytest.mark.parametrize(
    ("action", "params"),
    [
        (UPDATE, {"customer_id": "CUS-1001", "tier": "gold"}),
        (UPDATE, {"customer_id": "CUS-1001", "tier": "gold", "email": None}),
        (LIMIT, {"account": "ACC-1001", "limit": "1000"}),
        (LIMIT, {"account": "ACC-1001", "limit": "5000"}),
    ],
)
async def test_routine_changes_pass_without_a_human(
    gateway: Gateway, action: str, params: dict[str, Any]
) -> None:
    assert (await gateway.preview(action, params)).json()["intent"]["status"] == "approved"


async def test_condition_without_a_value_is_shown(gateway: Gateway) -> None:
    policy = (await gateway.operator.get("/admin/policies")).json()

    rule = next(r for r in policy["rules"] if r["id"] == "crm-email-needs-human")
    assert rule["conditions"] == [{"field": "email", "op": "present", "value": None}]
    assert policy["warnings"] == []
