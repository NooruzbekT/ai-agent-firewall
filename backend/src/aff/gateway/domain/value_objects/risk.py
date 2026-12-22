from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @staticmethod
    def from_score(score: int) -> RiskLevel:
        if not 0 <= score <= 100:
            raise ValueError("risk score must be within 0..100")
        if score < 25:
            return RiskLevel.LOW
        if score < 50:
            return RiskLevel.MEDIUM
        if score < 75:
            return RiskLevel.HIGH
        return RiskLevel.CRITICAL


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    score: int
    level: RiskLevel
    factors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if RiskLevel.from_score(self.score) is not self.level:
            raise ValueError("risk level does not match score")

    @classmethod
    def of(cls, score: int, factors: tuple[str, ...] = ()) -> RiskAssessment:
        clamped = max(0, min(100, score))
        return cls(clamped, RiskLevel.from_score(clamped), factors)
