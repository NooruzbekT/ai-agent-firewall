from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]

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


_SEVERITY = {level: rank for rank, level in enumerate(RiskLevel)}


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    score: int
    level: RiskLevel
    factors: tuple[str, ...] = ()
    # Оценка без вкладов, посчитанных по данным цели (доля остатка): по ним агент подбором
    # суммы восстановил бы эти данные. None — совпадает с полной оценкой.
    agent_score: int | None = None
    agent_factors: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if RiskLevel.from_score(self.score) is not self.level:
            raise ValueError("risk level does not match score")
        if self.agent_score is not None:
            RiskLevel.from_score(self.agent_score)

    @classmethod
    def of(
        cls,
        score: int,
        factors: tuple[str, ...] = (),
        *,
        agent_score: int | None = None,
        agent_factors: tuple[str, ...] | None = None,
    ) -> RiskAssessment:
        clamped = _clamp(score)
        agent = None if agent_score is None else _clamp(agent_score)
        return cls(clamped, RiskLevel.from_score(clamped), factors, agent, agent_factors)

    @property
    def agent_level(self) -> RiskLevel:
        return RiskLevel.from_score(self.score if self.agent_score is None else self.agent_score)

    @property
    def factors_for_agent(self) -> tuple[str, ...]:
        return self.factors if self.agent_factors is None else self.agent_factors


def _clamp(score: int) -> int:
    return max(0, min(100, score))
