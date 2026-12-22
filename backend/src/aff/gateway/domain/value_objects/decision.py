from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Effect(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]

    @staticmethod
    def strictest(*effects: Effect) -> Effect:
        if not effects:
            raise ValueError("at least one effect is required")
        return max(effects, key=lambda effect: effect.severity)


_SEVERITY = {Effect.ALLOW: 0, Effect.REQUIRE_APPROVAL: 1, Effect.DENY: 2}


@dataclass(frozen=True, slots=True)
class Decision:
    effect: Effect
    matched_rules: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    @classmethod
    def deny(cls, reason: str, rule: str | None = None) -> Decision:
        return cls(Effect.DENY, (rule,) if rule else (), (reason,))

    def escalate(self, effect: Effect, reason: str, rule: str | None = None) -> Decision:
        """Поднимает эффект минимум до `effect`; никогда не понижает."""
        rules = (*self.matched_rules, rule) if rule else self.matched_rules
        return Decision(Effect.strictest(self.effect, effect), rules, (*self.reasons, reason))
