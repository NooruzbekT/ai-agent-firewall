from __future__ import annotations

import math
from datetime import datetime, timedelta

from aff.gateway.application.dto import IssuedToken
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.token import IntentToken, TokenClaims
from aff.gateway.domain.ports.system import IdGenerator
from aff.gateway.domain.ports.token_signer import TokenSigner
from aff.shared.ids import IdPrefix
from aff.shared.jsontypes import JsonObject


class TokenService:
    def __init__(self, signer: TokenSigner, ids: IdGenerator, ttl: timedelta) -> None:
        if ttl <= timedelta(0):
            raise ValueError("token TTL must be positive")
        self._signer = signer
        self._ids = ids
        self._ttl = ttl

    def new_token(self, intent: Intent, now: datetime) -> IntentToken:
        """Привязывает срок заявки к токену; сохраняет оба вызывающий."""
        token = IntentToken.issue(
            jti=self._ids.new(IdPrefix.TOKEN),
            intent_id=intent.id,
            params_hash=intent.params_hash,
            now=now,
            expires_at=now + self._ttl,
        )
        intent.bind_token_expiry(token.expires_at)
        return token

    def present(self, token: IntentToken, intent: Intent) -> IssuedToken:
        """Детерминирован: один и тот же сохранённый токен всегда даёт одну строку."""
        claims = TokenClaims(
            jti=token.jti,
            intent_id=token.intent_id,
            action=str(intent.action),
            params_hash=token.params_hash,
            iat=math.floor(token.issued_at.timestamp()),
            exp=math.floor(token.expires_at.timestamp()),
        )
        return IssuedToken(self._signer.sign(claims), token.expires_at)


def token_event_data(token: IntentToken) -> JsonObject:
    return {"jti": token.jti, "expires_at": token.expires_at.isoformat()}
