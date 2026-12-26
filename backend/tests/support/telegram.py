from __future__ import annotations

import html
import re
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment, RiskLevel
from aff.gateway.infrastructure.connectors.manifest import load_manifests
from aff.gateway.infrastructure.notifications.telegram.cards import Cards
from aff.gateway.infrastructure.notifications.telegram.text import Times
from tests.fakes.system import DEFAULT_NOW

ADMIN = 1001
SECOND_ADMIN = 1002
STRANGER = 2002
SPECS = {
    spec.name: spec
    for manifest in load_manifests(Path(__file__).parents[2] / "config" / "connectors")
    for spec in manifest.specs
}


def cards(*specs: ActionSpec) -> Cards:
    known = {**SPECS, **{spec.name: spec for spec in specs}}
    return Cards(known.get, Times(timezone(timedelta(hours=6))))


def visible(text: str) -> str:
    """Telegram считает лимит по тексту после разбора разметки."""
    return html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\u00a0", " ")


def decision(*rules: str, reasons: tuple[str, ...] = ()) -> Decision:
    return Decision(Effect.REQUIRE_APPROVAL, rules or ("transfer-large-needs-human",), reasons)


def tainted() -> Decision:
    return decision(
        "transfer-large-needs-human", "taint:crm.customers.notes", reasons=("Agent read untrusted",)
    )


def risk(level: RiskLevel, *factors: str) -> RiskAssessment:
    score = {RiskLevel.LOW: 10, RiskLevel.MEDIUM: 32, RiskLevel.HIGH: 62, RiskLevel.CRITICAL: 90}
    return RiskAssessment(score[level], level, factors)


def transfer(intent_id: str = "int_000001", **changes: Any) -> Intent:
    intent = Intent.create(
        id=intent_id,
        agent_id="demo-agent",
        action=ActionName("bank", "transfer"),
        params={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": Decimal("2000.00")},
        decision=decision(reasons=("Перевод больше 1 000 требует подтверждения",)),
        preview=Preview(
            Simulation.NATIVE,
            Reversibility.COMPENSATABLE,
            would_succeed=True,
            before={
                "ACC-1001": {"name": "Operations", "balance": "50000.00"},
                "ACC-1002": {"name": "Payroll", "balance": "20000.00"},
            },
            after={
                "ACC-1001": {"name": "Operations", "balance": "48000.00"},
                "ACC-1002": {"name": "Payroll", "balance": "22000.00"},
            },
            diff=(
                DiffItem("ACC-1001.balance", "50000.00", "48000.00"),
                DiffItem("ACC-1002.balance", "20000.00", "22000.00"),
            ),
        ),
        risk=risk(RiskLevel.MEDIUM, "amount above 1000"),
        now=DEFAULT_NOW,
        reason="Оплата счёта поставщика",
        expires_at=DEFAULT_NOW + timedelta(minutes=10),
    )
    return replace(intent, **changes)


def other_action(name: str, params: dict[str, Any], preview: Preview, **changes: Any) -> Intent:
    connector, _, action = name.partition(".")
    return transfer(action=ActionName(connector, action), params=params, preview=preview, **changes)


def deletion() -> Intent:
    return other_action(
        "crm.delete_customer",
        {"customer_id": "CUS-1002"},
        Preview(
            Simulation.NATIVE,
            Reversibility.COMPENSATABLE,
            would_succeed=True,
            before={"CUS-1002": {"name": "Timur Bekov", "deleted_at": None}},
            after={"CUS-1002": {"name": "Timur Bekov", "deleted_at": "<execution time>"}},
            diff=(DiffItem("CUS-1002.deleted_at", None, "<execution time>"),),
        ),
    )


def export() -> Intent:
    return other_action(
        "crm.export_customers",
        {"destination": "s3://internal-reports", "fields": ["name", "email"]},
        Preview(
            Simulation.NATIVE,
            Reversibility.IRREVERSIBLE,
            would_succeed=True,
            after={
                "destination": "s3://internal-reports",
                "fields": ["name", "email"],
                "records": 8,
            },
            diff=(
                DiffItem("destination", None, "s3://internal-reports"),
                DiffItem("fields", None, ["name", "email"]),
                DiffItem("records", None, 8),
            ),
        ),
        risk=risk(RiskLevel.HIGH, "action is irreversible", "personal data requested: email"),
    )
