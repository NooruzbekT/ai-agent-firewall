from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.services.risk_scorer import (
    AMOUNT_FIELD,
    BALANCE_FROM,
    COUNTERPARTY_FIELD,
    PII_FIELD,
    PII_VALUES,
)
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.infrastructure.strict_yaml import load_yaml

_CHOICES = r"[A-Za-z0-9_.-]+(?:\|[A-Za-z0-9_.-]+)*"
# "<type>[<op><number>][?]", например "decimal>0", "str?", "enum(a|b)", "list[enum(a|b)]"
_TYPE_RE = re.compile(
    r"^(?P<type>str|email|phone|int|bool|decimal|list\[str\]"
    rf"|enum\((?P<choices>{_CHOICES})\)|list\[enum\((?P<list_choices>{_CHOICES})\)\])"
    r"(?:(?P<op>>=|<=|>|<)(?P<bound>-?\d+(?:\.\d+)?))?"
    r"(?P<optional>\?)?$"
)
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
SUMMARY_RE = re.compile(r"^\$(?P<fn>count|param)\((?P<arg>[a-z][a-z0-9_]*)\)$")
_FIELD_HINTS = frozenset({AMOUNT_FIELD, BALANCE_FROM, COUNTERPARTY_FIELD, PII_FIELD})
_LIST_HINTS = frozenset({PII_VALUES})
_GENERIC_SIMULATIONS = frozenset({Simulation.SNAPSHOT, Simulation.NONE})


class ManifestError(ValueError):
    pass


class AuthModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["bearer", "api_key_header"]
    secret_env: str
    header: str | None = None


class HttpCallModel(BaseModel):
    """Плейсхолдеры `{field}` в `path` и записи `body` — имена полей схемы."""

    model_config = ConfigDict(extra="forbid")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(pattern=r"^/")
    body: list[str] = Field(default_factory=list)


class SnapshotModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(pattern=r"^/")
    key: str | None = None


class AfterModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merge: list[str] | None = None
    set: dict[str, str | int | bool | None] | None = None
    summary: dict[str, str] | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> AfterModel:
        if sum(v is not None for v in (self.merge, self.set, self.summary)) != 1:
            raise ValueError("after needs exactly one of merge, set, summary")
        return self


class CompensationModel(HttpCallModel):
    body_from: str | None = Field(default=None, pattern=r"^response(\.[a-z][a-z0-9_]*)+$")


class HttpActionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: HttpCallModel
    snapshot: SnapshotModel
    after: AfterModel
    compensation: CompensationModel | None = None


class ResourceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(pattern=r"^/[^{}]*$")
    description: str = ""
    agent_fields: list[str] = Field(default_factory=list)
    untrusted_fields: list[str] = Field(default_factory=list)


class ActionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    params_schema: dict[str, str] = Field(alias="schema")
    simulation: Simulation
    reversibility: Reversibility
    description: str = ""
    risk_hints: dict[str, str | list[str]] = Field(default_factory=dict)
    agent_fields: list[str] = Field(default_factory=list)
    http: HttpActionModel | None = None


class ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connector: str
    base_url_env: str
    auth: AuthModel
    demo_controls: bool = False
    actions: dict[str, ActionModel]
    resources: dict[str, ResourceModel] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConnectorManifest:
    name: str
    base_url_env: str
    auth: AuthModel
    specs: tuple[ActionSpec, ...]
    http: Mapping[str, HttpActionModel] = field(default_factory=dict)
    demo_controls: bool = False
    resources: Mapping[str, ResourceModel] = field(default_factory=dict)

    @property
    def is_generic(self) -> bool:
        return bool(self.http)


def _choices(text: str | None) -> tuple[str, ...]:
    if text is None:
        return ()
    values = tuple(text.split("|"))
    if len(set(values)) != len(values):
        raise ManifestError(f"duplicate enum choices in {text!r}")
    return values


def parse_field(name: str, type_expr: str) -> FieldSpec:
    match = _TYPE_RE.fullmatch(type_expr.replace(" ", ""))
    if match is None:
        raise ManifestError(f"field {name!r}: unsupported type {type_expr!r}")
    if match["choices"] is not None:
        field_type, choices = FieldType.ENUM, _choices(match["choices"])
    elif match["list_choices"] is not None:
        field_type, choices = FieldType.ENUM_LIST, _choices(match["list_choices"])
    else:
        field_type, choices = FieldType(match["type"]), ()
    op, bound = match["op"], match["bound"]
    if op and field_type not in (FieldType.DECIMAL, FieldType.INT):
        raise ManifestError(f"field {name!r}: bounds apply only to numbers")
    value = Decimal(bound) if bound is not None else None
    if field_type is FieldType.INT and value is not None and value != value.to_integral_value():
        raise ManifestError(f"field {name!r}: an int bound must be an integer")
    return FieldSpec(
        name=name,
        type=field_type,
        required=match["optional"] is None,
        gt=value if op == ">" else None,
        gte=value if op == ">=" else None,
        lt=value if op == "<" else None,
        lte=value if op == "<=" else None,
        choices=choices,
    )


def _check_hints(where: str, model: ActionModel) -> None:
    """Неизвестный ключ или ссылка на несуществующее поле молча отключили бы фактор риска."""
    for key, value in model.risk_hints.items():
        if key in _FIELD_HINTS:
            if not isinstance(value, str) or value not in model.params_schema:
                raise ManifestError(f"{where}: risk hint {key!r} must name a schema field")
        elif key in _LIST_HINTS:
            if not isinstance(value, list):
                raise ManifestError(f"{where}: risk hint {key!r} must be a list")
        else:
            raise ManifestError(f"{where}: unknown risk hint {key!r}")


def _check_path(where: str, path: str, fields: Mapping[str, FieldSpec]) -> None:
    for name in _PLACEHOLDER_RE.findall(path):
        spec = fields.get(name)
        if spec is None or not spec.required or spec.type is not FieldType.STR:
            raise ManifestError(f"{where}: path placeholder {{{name}}} must be a required str")
    rest = _PLACEHOLDER_RE.sub("", path)
    if "{" in rest or "}" in rest:
        raise ManifestError(f"{where}: malformed path {path!r}")


def _check_fields(where: str, names: list[str], fields: Mapping[str, FieldSpec]) -> None:
    unknown = [n for n in names if n not in fields]
    if unknown:
        raise ManifestError(f"{where}: unknown fields {unknown}")


def _check_http(where: str, model: ActionModel, fields: Mapping[str, FieldSpec]) -> None:
    http = model.http
    if http is None:
        return
    _check_path(f"{where}.request", http.request.path, fields)
    _check_fields(f"{where}.request.body", http.request.body, fields)
    if model.simulation not in _GENERIC_SIMULATIONS:
        raise ManifestError(f"{where}: an http action simulates by snapshot or not at all")
    _check_path(f"{where}.snapshot", http.snapshot.path, fields)
    key = http.snapshot.key
    if key is not None and (key not in fields or not fields[key].required):
        raise ManifestError(f"{where}.snapshot.key: {key!r} must be a required field")
    if http.after.merge is not None:
        _check_fields(f"{where}.after.merge", http.after.merge, fields)
    for name, expr in (http.after.summary or {}).items():
        match = SUMMARY_RE.fullmatch(expr)
        if match is None:
            raise ManifestError(f"{where}.after.summary.{name}: unsupported expression {expr!r}")
        if match["fn"] == "param":
            _check_fields(f"{where}.after.summary.{name}", [match["arg"]], fields)
    compensatable = model.reversibility is Reversibility.COMPENSATABLE
    if compensatable != (http.compensation is not None):
        raise ManifestError(f"{where}: compensation is required exactly for compensatable actions")
    if http.compensation is not None:
        _check_path(f"{where}.compensation", http.compensation.path, fields)
        _check_fields(f"{where}.compensation.body", http.compensation.body, fields)


def _spec(connector: str, action: str, model: ActionModel) -> ActionSpec:
    if not _NAME_RE.fullmatch(action):
        raise ManifestError(f"invalid action name {action!r}")
    for name in model.params_schema:
        if not _NAME_RE.fullmatch(name):
            raise ManifestError(f"{connector}.{action}: invalid field name {name!r}")
    fields = tuple(parse_field(name, expr) for name, expr in model.params_schema.items())
    _check_hints(f"{connector}.{action}", model)
    for name in model.agent_fields:
        if not _NAME_RE.fullmatch(name):
            raise ManifestError(f"{connector}.{action}: invalid agent field {name!r}")
    _check_http(f"{connector}.{action}", model, {f.name: f for f in fields})
    hints = {k: (v if isinstance(v, str) else tuple(v)) for k, v in model.risk_hints.items()}
    return ActionSpec(
        name=ActionName(connector, action),
        fields=fields,
        simulation=model.simulation,
        reversibility=model.reversibility,
        description=model.description,
        risk_hints=hints,
        agent_fields=frozenset(model.agent_fields),
    )


def parse_manifest(data: object) -> ConnectorManifest:
    try:
        model = ManifestModel.model_validate(data)
    except ValidationError as exc:
        raise ManifestError(f"invalid manifest: {exc}") from exc
    if not _NAME_RE.fullmatch(model.connector):
        raise ManifestError(f"invalid connector name {model.connector!r}")
    if not model.actions:
        raise ManifestError(f"{model.connector}: manifest declares no actions")
    specs = tuple(_spec(model.connector, name, action) for name, action in model.actions.items())
    http = {name: a.http for name, a in model.actions.items() if a.http is not None}
    if http and len(http) != len(model.actions):
        raise ManifestError(f"{model.connector}: either every action has `http` or none does")
    for name, resource in model.resources.items():
        if not _NAME_RE.fullmatch(name):
            raise ManifestError(f"{model.connector}: invalid resource name {name!r}")
        for field_name in (*resource.agent_fields, *resource.untrusted_fields):
            if not _NAME_RE.fullmatch(field_name):
                raise ManifestError(f"{model.connector}.{name}: invalid field {field_name!r}")
    return ConnectorManifest(
        model.connector,
        model.base_url_env,
        model.auth,
        specs,
        http,
        model.demo_controls,
        model.resources,
    )


def load_manifest(path: Path) -> ConnectorManifest:
    try:
        data = load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"cannot read manifest {path}: {exc}") from exc
    return parse_manifest(data)


def load_manifests(directory: Path) -> tuple[ConnectorManifest, ...]:
    manifests = tuple(load_manifest(p) for p in sorted(directory.glob("*.yaml")))
    names = [m.name for m in manifests]
    if len(set(names)) != len(names):
        raise ManifestError(f"duplicate connector names in {directory}")
    return manifests
