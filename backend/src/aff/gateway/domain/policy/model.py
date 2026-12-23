from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from aff.gateway.domain.policy.regex_guard import has_nested_quantifier
from aff.gateway.domain.value_objects.action_name import ActionName, is_valid_action_pattern
from aff.gateway.domain.value_objects.decision import Effect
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


_LIST_OPERATORS = frozenset({Operator.IN, Operator.NOT_IN, Operator.CONTAINS_ANY})
_ORDER_OPERATORS = frozenset({Operator.GT, Operator.GTE, Operator.LT, Operator.LTE})


def _is_finite_number(value: JsonValue) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return False
    return Decimal(repr(value) if isinstance(value, float) else value).is_finite()


@dataclass(frozen=True, slots=True)
class Condition:
    field: str
    op: Operator
    value: JsonValue

    def __post_init__(self) -> None:
        if not self.field:
            raise ValueError("condition field is required")
        if self.op in _LIST_OPERATORS and not isinstance(self.value, list | tuple):
            raise ValueError(f"operator {self.op} needs a list value")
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
class Rule:
    id: str
    action: str
    effect: Effect
    reason: str | None = None
    agents: tuple[str, ...] | None = None
    conditions: tuple[Condition, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("rule id is required")
        if not is_valid_action_pattern(self.action):
            raise ValueError(f"rule {self.id}: invalid action pattern {self.action!r}")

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
