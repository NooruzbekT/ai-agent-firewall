from __future__ import annotations

from typing import Protocol

from aff.gateway.domain.entities.token import TokenClaims


class TokenSigner(Protocol):
    def sign(self, claims: TokenClaims) -> str: ...

    def verify(self, token: str) -> TokenClaims:
        """Проверяет только формат и подпись; бросает TokenInvalidError. Срок не проверяется."""
        ...
