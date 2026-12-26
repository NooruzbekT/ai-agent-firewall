from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    ValidationError,
    WithJsonSchema,
    create_model,
)

from aff.gateway.domain.connectors import ActionSpec, FieldSpec, FieldType
from aff.gateway.domain.errors import InvalidParamsError, field_errors
from aff.shared.jsontypes import JsonObject
from aff.shared.money import parse_money
from aff.shared.text import visible_text

MAX_STR = 256
MAX_LIST = 50

_Str = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_STR),
    AfterValidator(visible_text),
]
_Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    AfterValidator(visible_text),
]
_Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ()-]{5,32}$")]
_Money = Annotated[Decimal, BeforeValidator(parse_money)]


def _one_of(choices: tuple[str, ...]) -> Any:
    def check(value: str) -> str:
        if value not in choices:
            raise ValueError(f"must be one of: {', '.join(choices)}")
        return value

    return Annotated[
        _Str, AfterValidator(check), WithJsonSchema({"type": "string", "enum": list(choices)})
    ]


def _distinct(values: list[str]) -> list[str]:
    if len(set(values)) != len(values):
        raise ValueError("items must be unique")
    return values


def _number_bounds(spec: FieldSpec) -> dict[str, int | float]:
    """Границы JSON Schema как JSON-числа; pydantic отдал бы границы Decimal строками."""
    bounds: dict[str, int | float] = {}
    for key, value in (
        ("exclusiveMinimum", spec.gt),
        ("minimum", spec.gte),
        ("exclusiveMaximum", spec.lt),
        ("maximum", spec.lte),
    ):
        if value is not None:
            bounds[key] = int(value) if value == value.to_integral_value() else float(value)
    return bounds


def _annotation(spec: FieldSpec) -> Any:
    bounds = Field(gt=spec.gt, ge=spec.gte, lt=spec.lt, le=spec.lte)
    match spec.type:
        case FieldType.STR:
            base: Any = _Str
        case FieldType.EMAIL:
            base = _Email
        case FieldType.PHONE:
            base = _Phone
        case FieldType.DECIMAL:
            money = {"anyOf": [{"type": "number"}, {"type": "string"}], **_number_bounds(spec)}
            base = Annotated[_Money, bounds, WithJsonSchema(money)]
        case FieldType.INT:
            integer = {"type": "integer", **_number_bounds(spec)}
            base = Annotated[StrictInt, bounds, WithJsonSchema(integer)]
        case FieldType.BOOL:
            base = StrictBool
        case FieldType.STR_LIST:
            base = Annotated[list[_Str], Field(min_length=1, max_length=MAX_LIST)]
        case FieldType.ENUM:
            base = _one_of(spec.choices)
        case FieldType.ENUM_LIST:
            item = _one_of(spec.choices)
            base = Annotated[
                list[item],  # type: ignore[valid-type]
                Field(min_length=1, max_length=MAX_LIST, json_schema_extra={"uniqueItems": True}),
                AfterValidator(_distinct),
            ]
    return base if spec.required else base | None


def build_model(spec: ActionSpec) -> type[BaseModel]:
    fields: dict[str, Any] = {
        f.name: (_annotation(f), ... if f.required else None) for f in spec.fields
    }
    return create_model(
        f"Params_{spec.name.connector}_{spec.name.action}",
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )


class PydanticParamsValidator:
    """Модели кешируются по имени действия: после перезагрузки манифеста нужен новый валидатор."""

    def __init__(self) -> None:
        self._models: dict[str, type[BaseModel]] = {}

    def _model(self, spec: ActionSpec) -> type[BaseModel]:
        key = str(spec.name)
        if key not in self._models:
            self._models[key] = build_model(spec)
        return self._models[key]

    def validate(self, spec: ActionSpec, raw: Mapping[str, object]) -> JsonObject:
        try:
            parsed = self._model(spec).model_validate(dict(raw))
        except ValidationError as exc:
            errors = field_errors(
                (".".join(str(p) for p in err["loc"]), err["msg"])
                for err in exc.errors(include_input=False, include_url=False)
            )
            raise InvalidParamsError(
                f"Parameters for {spec.name} failed validation",
                {"action": str(spec.name), **errors},
            ) from None
        result: JsonObject = parsed.model_dump(exclude_none=True)
        return result

    def json_schema(self, spec: ActionSpec) -> JsonObject:
        schema: JsonObject = self._model(spec).model_json_schema()
        return schema
