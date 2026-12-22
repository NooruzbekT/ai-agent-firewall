from __future__ import annotations

import re
from dataclasses import dataclass

from aff.gateway.domain.errors import UnknownActionError

_PART = r"[a-z][a-z0-9_]*"
_NAME_RE = re.compile(rf"^({_PART})\.({_PART})$")
_PATTERN_RE = re.compile(rf"^(\*|{_PART}\.\*|{_PART}\.{_PART})$")


@dataclass(frozen=True, slots=True)
class ActionName:
    connector: str
    action: str

    def __post_init__(self) -> None:
        if not _NAME_RE.fullmatch(f"{self.connector}.{self.action}"):
            raise UnknownActionError(details={"action": f"{self.connector}.{self.action}"})

    @classmethod
    def parse(cls, value: str) -> ActionName:
        match = _NAME_RE.fullmatch(value.strip())
        if match is None:
            raise UnknownActionError(details={"action": value})
        return cls(match.group(1), match.group(2))

    def matches(self, pattern: str) -> bool:
        if pattern == "*":
            return True
        if pattern.endswith(".*"):
            return pattern[:-2] == self.connector
        return pattern == str(self)

    def __str__(self) -> str:
        return f"{self.connector}.{self.action}"


def is_valid_action_pattern(pattern: str) -> bool:
    return _PATTERN_RE.fullmatch(pattern) is not None
