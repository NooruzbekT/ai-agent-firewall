from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum

from aff.gateway.domain.policy.regex_guard import has_nested_quantifier
from aff.gateway.domain.value_objects.action_name import ActionName, is_valid_action_pattern
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.shared.jsontypes import JsonValue


class Operator(StrEnum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IN = "in"
    NOT_IN = "not_in"
    CONTAINS_ANY = "contains_any"
    MATCHES = "matches"
    PRESENT = "present"


_LIST_OPERATORS = frozenset({Operator.IN, Operator.NOT_IN, Operator.CONTAINS_ANY})
_ORDER_OPERATORS = frozenset({Operator.GT, Operator.GTE, Operator.LT, Operator.LTE})
MIN_WINDOW = timedelta(minutes=1)
MAX_WINDOW = timedelta(days=31)


def _is_finite_number(value: JsonValue) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return False
    return Decimal(repr(value) if isinstance(value, float) else value).is_finite()


@dataclass(frozen=True, slots=True)
class Condition:
    field: str
    op: Operator
    value: JsonValue = None

    def __post_init__(self) -> None:
        if not self.field:
            raise ValueError("condition field is required")
        if self.op is Operator.PRESENT and self.value is not None:
            raise ValueError("operator present takes no value")
        if self.op in _LIST_OPERATORS and not (isinstance(self.value, list | tuple) and self.value):
            raise ValueError(f"operator {self.op} needs a non-empty list value")
        if self.op in _ORDER_OPERATORS and not _is_finite_number(self.value):
            raise ValueError(f"operator {self.op} needs a finite number, got {self.value!r}")
        if self.op is Operator.MATCHES:
            if not isinstance(self.value, str):
                raise ValueError("operator matches needs a regex string")
            try:
                re.compile(self.value)
            except re.error as exc:
                raise ValueError(f"invalid regex {self.value!r}: {exc}") from exc
            if has_nested_quantifier(self.value):
                raise ValueError(
                    f"regex {self.value!r} has nested quantifiers (catastrophic backtracking)"
                )


@dataclass(frozen=True, slots=True)
class RollingLimit:
    """Сумма `field` по разрешённым операциям за скользящее окно плюс текущая > `maximum`;
    без `field` — число операций.

    Считаются операции с теми же значениями `group_by`, при `per_agent` — одного агента.
    """

    window: timedelta
    maximum: Decimal
    field: str | None = None
    per_agent: bool = True
    group_by: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not MIN_WINDOW <= self.window <= MAX_WINDOW:
            raise ValueError("limit window must be between 1m and 31d")
        if not self.maximum.is_finite() or self.maximum <= 0:
            raise ValueError(f"limit max must be a positive number, got {self.maximum}")
        if len(set(self.group_by)) != len(self.group_by) or self.field in self.group_by:
            raise ValueError("limit group_by must list distinct fields other than the limited one")


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    action: str
    effect: Effect
    reason: str | None = None
    agents: tuple[str, ...] | None = None
    conditions: tuple[Condition, ...] = ()
    limit: RollingLimit | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("rule id is required")
        if not is_valid_action_pattern(self.action):
            raise ValueError(f"rule {self.id}: invalid action pattern {self.action!r}")
        if self.agents is not None and not self.agents:
            raise ValueError(f"rule {self.id}: agents must not be empty")
        if self.limit is None:
            return
        if self.effect is Effect.ALLOW:
            raise ValueError(f"rule {self.id}: limit works only with deny or require_approval")
        if "*" in self.action:
            raise ValueError(f"rule {self.id}: limit needs an exact action, not a pattern")

    def targets(self, action: ActionName, agent_id: str) -> bool:
        if self.agents is not None and agent_id not in self.agents:
            return False
        return action.matches(self.action)


@dataclass(frozen=True, slots=True)
class ReadRule:
    """Разрешение на `/v1/read`: `connector.resource`, `connector.*` или `*`."""

    resource: str
    agents: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not is_valid_action_pattern(self.resource):
            raise ValueError(f"read rule: invalid resource pattern {self.resource!r}")

    def allows(self, resource: ActionName, agent_id: str) -> bool:
        if self.agents is not None and agent_id not in self.agents:
            return False
        return resource.matches(self.resource)


@dataclass(frozen=True, slots=True)
class Policy:
    rules: tuple[Rule, ...]
    default_effect: Effect = Effect.DENY
    reads: tuple[ReadRule, ...] = ()
    # Операция с риском от этого уровня не исполняется без человека; None — риск не влияет.
    human_from_risk: RiskLevel | None = RiskLevel.CRITICAL

    def needs_human_at(self, level: RiskLevel) -> bool:
        return self.human_from_risk is not None and level.severity >= self.human_from_risk.severity

    def limits(self, action: ActionName, agent_id: str) -> tuple[tuple[Rule, RollingLimit], ...]:
        return tuple((r, r.limit) for r in self.rules if r.limit and r.targets(action, agent_id))

    def without_limits(self) -> Policy:
        return replace(self, rules=tuple(r for r in self.rules if r.limit is None))

    def allows_read(self, connector: str, resource: str, agent_id: str) -> bool:
        """Чтение не в списке `reads` запрещено при любом `default_effect`: человеку
        на подтверждение чтение не уходит."""
        name = ActionName(connector, resource)
        return any(rule.allows(name, agent_id) for rule in self.reads)

    def __post_init__(self) -> None:
        if self.default_effect is Effect.ALLOW:
            raise ValueError("default effect must be deny or require_approval (fail closed)")
        ids = [rule.id for rule in self.rules]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate rule ids: {', '.join(duplicates)}")
