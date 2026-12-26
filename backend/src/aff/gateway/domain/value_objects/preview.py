from __future__ import annotations

import json
from dataclasses import dataclass, field

from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.shared.crypto import sha256_hex
from aff.shared.jsontypes import JsonObject, JsonValue

VERSION_LENGTH = 16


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

    @property
    def version(self) -> str:
        """Отпечаток показанного человеку. Агенту не отдаётся: по нему подбираются скрытые
        значения."""
        shown = [self.would_succeed, self.error, self.before, self.after]
        return sha256_hex(json.dumps(shown, sort_keys=True, default=str))[:VERSION_LENGTH]
