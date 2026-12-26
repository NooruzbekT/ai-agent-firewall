from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from aff.gateway.domain.policy.model import Policy
from aff.shared.crypto import sha256_hex


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy: Policy
    raw: str

    @property
    def sha256(self) -> str:
        """От прочитанного текста: у файла с CRLF отличается от `sha256sum`."""
        return sha256_hex(self.raw)


class PolicySource(Protocol):
    def load(self) -> LoadedPolicy:
        """Одно чтение: `raw` — ровно тот текст, из которого получена `policy`.

        Бросает ValueError, если источник не читается или политика невалидна.
        """
        ...
