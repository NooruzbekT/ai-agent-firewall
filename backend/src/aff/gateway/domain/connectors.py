from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.preview import DiffItem
from aff.shared.jsontypes import JsonObject

# Коды ошибок, общие для ядра и коннекторов.
CONNECTOR_UNAVAILABLE = "connector_unavailable"  # соединение не установлено, запрос не ушёл
INVALID_PATH_VALUE = "invalid_path_value"  # запрос не отправлен: небезопасное значение пути
STATE_CHANGED = "state_changed"  # после операции значение изменили: откат его затёр бы
STATE_UNVERIFIED = "state_unverified"  # текущее состояние не прочитано, откат не отправлен


class FieldType(StrEnum):
    STR = "str"
    EMAIL = "email"
    PHONE = "phone"
    DECIMAL = "decimal"
    INT = "int"
    BOOL = "bool"
    STR_LIST = "list[str]"
    ENUM = "enum"
    ENUM_LIST = "list[enum]"


_ENUM_TYPES = frozenset({FieldType.ENUM, FieldType.ENUM_LIST})


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    type: FieldType
    required: bool = True
    gt: Decimal | None = None
    gte: Decimal | None = None
    lt: Decimal | None = None
    lte: Decimal | None = None
    description: str = ""
    choices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (self.type in _ENUM_TYPES) != bool(self.choices):
            raise ValueError(f"field {self.name}: choices go with enum types only")


@dataclass(frozen=True, slots=True)
class ActionSpec:
    name: ActionName
    fields: tuple[FieldSpec, ...]
    simulation: Simulation
    reversibility: Reversibility
    description: str = ""
    risk_hints: Mapping[str, str | tuple[str, ...]] = field(default_factory=dict)
    # Поля состояния цели, значения которых видит агент; пусто — не видит ни одного.
    agent_fields: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        names = [f.name for f in self.fields]
        if len(names) != len(set(names)):
            raise ValueError(f"duplicate field in {self.name}")

    @property
    def connector(self) -> str:
        return self.name.connector

    @property
    def is_irreversible(self) -> bool:
        return self.reversibility is Reversibility.IRREVERSIBLE

    def get_field(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    def hint(self, key: str) -> str | None:
        value = self.risk_hints.get(key)
        return value if isinstance(value, str) else None

    def hint_list(self, key: str) -> tuple[str, ...]:
        value = self.risk_hints.get(key)
        if value is None:
            return ()
        return (value,) if isinstance(value, str) else value


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """`ok=False`: сама симуляция не выполнилась, шлюз обязан сделать fail closed."""

    ok: bool
    would_succeed: bool
    before: JsonObject = field(default_factory=dict)
    after: JsonObject = field(default_factory=dict)
    diff: tuple[DiffItem, ...] = ()
    error: str | None = None

    @classmethod
    def failed(cls, reason: str) -> SimulationResult:
        return cls(ok=False, would_succeed=False, error=reason)


class ExecutionOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    outcome: ExecutionOutcome
    external_ref: str | None = None
    data: JsonObject = field(default_factory=dict)
    compensation_data: JsonObject = field(default_factory=dict)
    error: str | None = None
    # Цель отказала самому шлюзу (401/403/429, ключ идемпотентности занят), а не действию:
    # о судьбе более ранней попытки такой ответ ничего не говорит.
    refused: bool = False


@dataclass(frozen=True, slots=True)
class CompensationResult:
    succeeded: bool
    before: JsonObject = field(default_factory=dict)
    after: JsonObject = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class SecurityEvent:
    id: str
    connector: str
    occurred_at: datetime
    reason: str
    method: str
    path: str
    client: str | None = None
