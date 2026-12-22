from __future__ import annotations

import re
from dataclasses import dataclass

from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.crypto import constant_time_equals, fingerprint
from aff.shared.jsontypes import JsonObject

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ParamsFingerprint:
    """SHA-256 от canonical_json({action, params}); params уже должны пройти валидацию схемой."""

    value: str

    def __post_init__(self) -> None:
        if not _HEX64.fullmatch(self.value):
            raise ValueError("fingerprint must be 64 lowercase hex chars")

    @classmethod
    def of(cls, action: ActionName, params: JsonObject) -> ParamsFingerprint:
        return cls(fingerprint({"action": str(action), "params": params}))

    def matches(self, other: ParamsFingerprint) -> bool:
        return constant_time_equals(self.value, other.value)

    def __str__(self) -> str:
        return self.value
