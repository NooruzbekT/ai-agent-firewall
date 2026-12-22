from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from aff.gateway.domain.errors import (
    InvalidStateError,
    TokenAlreadyUsedError,
    TokenExpiredError,
    TokenRevokedError,
)
from aff.gateway.domain.value_objects.enums import TokenStatus
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint


@dataclass(frozen=True, slots=True)
class TokenClaims:
    """Подписываемый payload токена; `iat`/`exp` — Unix-секунды."""

    jti: str
    intent_id: str
    action: str
    params_hash: ParamsFingerprint
    iat: int
    exp: int


@dataclass(slots=True)
class IntentToken:
    jti: str
    intent_id: str
    params_hash: ParamsFingerprint
    status: TokenStatus
    issued_at: datetime
    expires_at: datetime
    used_at: datetime | None = None
    revoked_reason: str | None = None

    def __post_init__(self) -> None:
        self.status = TokenStatus(self.status)

    @classmethod
    def issue(
        cls,
        *,
        jti: str,
        intent_id: str,
        params_hash: ParamsFingerprint,
        now: datetime,
        expires_at: datetime,
    ) -> IntentToken:
        if expires_at <= now:
            raise ValueError("token must expire after issue time")
        return cls(
            jti=jti,
            intent_id=intent_id,
            params_hash=params_hash,
            status=TokenStatus.ISSUED,
            issued_at=now,
            expires_at=expires_at,
        )

    def is_expired_at(self, now: datetime) -> bool:
        return now >= self.expires_at

    def assert_usable(self, now: datetime) -> None:
        """Проходит только неистёкший `issued`. Порядок ошибок: used -> revoked -> expired."""
        if self.status is TokenStatus.ISSUED and not self.is_expired_at(now):
            return
        details = {"jti": self.jti, "intent_id": self.intent_id}
        if self.status is TokenStatus.USED:
            raise TokenAlreadyUsedError(details=details)
        if self.status is TokenStatus.REVOKED:
            raise TokenRevokedError(details=details)
        raise TokenExpiredError(details=details)

    def _leave_issued(self, to: TokenStatus) -> None:
        if self.status is not TokenStatus.ISSUED:
            raise InvalidStateError(
                f"Token cannot move from {self.status} to {to}",
                {"jti": self.jti, "from": str(self.status), "to": str(to)},
            )
        self.status = to

    def use(self, at: datetime) -> None:
        self._leave_issued(TokenStatus.USED)
        self.used_at = at

    def revoke(self, reason: str) -> None:
        self._leave_issued(TokenStatus.REVOKED)
        self.revoked_reason = reason

    def expire(self) -> None:
        self._leave_issued(TokenStatus.EXPIRED)
