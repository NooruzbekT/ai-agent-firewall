from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aff.gateway.domain.policy.model import (
    Condition,
    Operator,
    Policy,
    ReadRule,
    RollingLimit,
    Rule,
)
from aff.gateway.domain.ports.policy_source import LoadedPolicy
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.infrastructure.strict_yaml import load_yaml
from aff.shared.jsontypes import JsonValue

_WINDOW_RE = re.compile(r"([1-9][0-9]{0,4})([mhd])")
_WINDOW_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


class PolicyLoadError(ValueError):
    pass


class ConditionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1)
    op: Operator
    value: object = None

    @model_validator(mode="after")
    def _value_fits_operator(self) -> Self:
        if ("value" in self.model_fields_set) is (self.op is Operator.PRESENT):
            needs = "takes no" if self.op is Operator.PRESENT else "needs a"
            raise ValueError(f"operator {self.op} {needs} value")
        return self


class LimitModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window: str
    max: int | float
    field: str | None = Field(default=None, min_length=1)
    per_agent: bool = True
    group_by: list[str] = Field(default_factory=list)


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    effect: Effect
    reason: str | None = None
    agents: list[str] | None = None
    conditions: list[ConditionModel] = Field(default_factory=list)
    limit: LimitModel | None = None


class ReadModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource: str = Field(min_length=1)
    agents: list[str] | None = None


class PolicyModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_effect: Effect = Effect.DENY
    rules: list[RuleModel] = Field(default_factory=list)
    reads: list[ReadModel] = Field(default_factory=list)
    human_from_risk: RiskLevel | None = RiskLevel.CRITICAL


def to_json_value(value: object) -> JsonValue:
    """YAML-скаляры -> JSON-значения; float идут через repr, чтобы 0.1 осталось ровно 0.1."""
    if value is None or isinstance(value, bool | int | str | Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return [to_json_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): to_json_value(v) for k, v in value.items()}
    raise PolicyLoadError(f"unsupported value type {type(value).__name__}")


def _window(text: str) -> dt.timedelta:
    match = _WINDOW_RE.fullmatch(text)
    if match is None:
        raise PolicyLoadError(f"limit window must look like 30m, 24h or 7d, got {text!r}")
    return dt.timedelta(**{_WINDOW_UNITS[match[2]]: int(match[1])})


def _limit(model: LimitModel) -> RollingLimit:
    return RollingLimit(
        window=_window(model.window),
        maximum=Decimal(repr(model.max)),
        field=model.field,
        per_agent=model.per_agent,
        group_by=tuple(model.group_by),
    )


def _rule(model: RuleModel) -> Rule:
    try:
        limit = _limit(model.limit) if model.limit is not None else None
    except ValueError as exc:
        raise PolicyLoadError(f"rule {model.id}: {exc}") from exc
    return Rule(
        id=model.id,
        action=model.action,
        effect=model.effect,
        reason=model.reason,
        agents=tuple(model.agents) if model.agents is not None else None,
        conditions=tuple(
            Condition(c.field, c.op, to_json_value(c.value)) for c in model.conditions
        ),
        limit=limit,
    )


def parse_policy(text: str) -> Policy:
    try:
        data = load_yaml(text)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"invalid YAML: {exc}") from exc
    try:
        model = PolicyModel.model_validate(data if data is not None else {})
    except ValidationError as exc:
        raise PolicyLoadError(f"invalid policy: {exc}") from exc
    try:
        rules = tuple(_rule(rule) for rule in model.rules)
        reads = tuple(
            ReadRule(r.resource, tuple(r.agents) if r.agents is not None else None)
            for r in model.reads
        )
        return Policy(
            rules=rules,
            default_effect=model.default_effect,
            reads=reads,
            human_from_risk=model.human_from_risk,
        )
    except ValueError as exc:
        raise PolicyLoadError(str(exc)) from exc


class YamlPolicySource:
    """Перечитывает файл при каждом load: reload без перезапуска."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> LoadedPolicy:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except OSError as exc:
            raise PolicyLoadError(f"cannot read {self._path}: {exc}") from exc
        return LoadedPolicy(parse_policy(raw), raw)
