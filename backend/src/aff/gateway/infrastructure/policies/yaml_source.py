from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aff.gateway.domain.policy.model import Condition, Operator, Policy, ReadRule, Rule
from aff.gateway.domain.ports.policy_source import LoadedPolicy
from aff.gateway.domain.value_objects.decision import Effect
from aff.shared.jsontypes import JsonValue


class PolicyLoadError(ValueError):
    pass


class ConditionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1)
    op: Operator
    value: object


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    effect: Effect
    reason: str | None = None
    agents: list[str] | None = None
    conditions: list[ConditionModel] = Field(default_factory=list)


class ReadModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource: str = Field(min_length=1)
    agents: list[str] | None = None


class PolicyModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_effect: Effect = Effect.DENY
    rules: list[RuleModel] = Field(default_factory=list)
    reads: list[ReadModel] = Field(default_factory=list)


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


def parse_policy(text: str) -> Policy:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"invalid YAML: {exc}") from exc
    try:
        model = PolicyModel.model_validate(data if data is not None else {})
    except ValidationError as exc:
        raise PolicyLoadError(f"invalid policy: {exc}") from exc
    try:
        rules = tuple(
            Rule(
                id=rule.id,
                action=rule.action,
                effect=rule.effect,
                reason=rule.reason,
                agents=tuple(rule.agents) if rule.agents is not None else None,
                conditions=tuple(
                    Condition(c.field, c.op, to_json_value(c.value)) for c in rule.conditions
                ),
            )
            for rule in model.rules
        )
        reads = tuple(
            ReadRule(r.resource, tuple(r.agents) if r.agents is not None else None)
            for r in model.reads
        )
        return Policy(rules=rules, default_effect=model.default_effect, reads=reads)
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
