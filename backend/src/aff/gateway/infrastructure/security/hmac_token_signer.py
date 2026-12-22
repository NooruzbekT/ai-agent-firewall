from __future__ import annotations

import json
from typing import Final

from aff.gateway.domain.entities.token import TokenClaims
from aff.gateway.domain.errors import TokenInvalidError
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.shared.crypto import b64url_decode, b64url_encode, constant_time_equals, hmac_sha256

MAX_TOKEN_LENGTH: Final = 1024
_STR_CLAIMS: Final = ("jti", "intent_id", "action", "params_hash")
_INT_CLAIMS: Final = ("iat", "exp")
_CLAIMS: Final = frozenset((*_STR_CLAIMS, *_INT_CLAIMS))


class HmacTokenSigner:
    """`b64url(payload JSON).b64url(HMAC-SHA256(secret, b64url payload))`."""

    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("token secret must not be empty")
        self._secret = secret

    def sign(self, claims: TokenClaims) -> str:
        payload = {
            "jti": claims.jti,
            "intent_id": claims.intent_id,
            "action": claims.action,
            "params_hash": claims.params_hash.value,
            "iat": claims.iat,
            "exp": claims.exp,
        }
        body = b64url_encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        return f"{body}.{self._mac(body)}"

    def verify(self, token: str) -> TokenClaims:
        if len(token) > MAX_TOKEN_LENGTH or token.count(".") != 1:
            raise TokenInvalidError(details={"reason": "format"})
        body, mac = token.split(".")
        if not constant_time_equals(mac, self._mac(body)):
            raise TokenInvalidError(details={"reason": "signature"})
        try:
            data = json.loads(b64url_decode(body))
            if not isinstance(data, dict) or set(data) != _CLAIMS:
                raise ValueError("unexpected claims")
            if not all(isinstance(data[k], str) and data[k] for k in _STR_CLAIMS):
                raise ValueError("string claims")
            if not all(type(data[k]) is int for k in _INT_CLAIMS):
                raise ValueError("integer claims")
            return TokenClaims(
                jti=data["jti"],
                intent_id=data["intent_id"],
                action=data["action"],
                params_hash=ParamsFingerprint(data["params_hash"]),
                iat=data["iat"],
                exp=data["exp"],
            )
        except (ValueError, UnicodeDecodeError) as exc:
            raise TokenInvalidError(details={"reason": "payload"}) from exc

    def _mac(self, body: str) -> str:
        return b64url_encode(hmac_sha256(self._secret, body))
