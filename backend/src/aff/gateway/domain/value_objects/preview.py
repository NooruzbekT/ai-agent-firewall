from __future__ import annotations

from dataclasses import dataclass, field

from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.shared.jsontypes import JsonObject, JsonValue


@dataclass(frozen=True, slots=True)
class DiffItem:
    path: str
    before: JsonValue
    after: JsonValue


@dataclass(frozen=True, slots=True)
class Preview:
    simulation: Simulation
    reversibility: Reversibility
    would_succeed: bool
    before: JsonObject = field(default_factory=dict)
    after: JsonObject = field(default_factory=dict)
    diff: tuple[DiffItem, ...] = ()
    error: str | None = None
