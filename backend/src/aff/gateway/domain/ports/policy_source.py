from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from aff.gateway.domain.policy.model import Policy


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy: Policy
    raw: str


class PolicySource(Protocol):
    def load(self) -> LoadedPolicy:
        """Одно чтение: `raw` — ровно тот текст, из которого получена `policy`.

        Бросает ValueError, если источник не читается или политика невалидна.
        """
        ...
