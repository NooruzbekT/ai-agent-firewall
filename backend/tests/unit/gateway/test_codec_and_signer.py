from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from aff.gateway.domain.entities.token import TokenClaims
from aff.gateway.domain.errors import TokenInvalidError
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.gateway.infrastructure.db.column_types import UtcDateTime
from aff.gateway.infrastructure.db.jsoncodec import dumps, loads
from aff.gateway.infrastructure.security.hmac_token_signer import MAX_TOKEN_LENGTH, HmacTokenSigner
from aff.shared.crypto import b64url_decode, b64url_encode
from aff.shared.jsontypes import JsonValue

CLAIMS = TokenClaims(
    jti="tok_1",
    intent_id="int_1",
    action="bank.transfer",
    params_hash=ParamsFingerprint("a" * 64),
    iat=1_800_000_000,
    exp=1_800_000_120,
)


class TestJsonCodec:
    @pytest.mark.parametrize(
        "value",
        [
            Decimal("250.00"),
            Decimal("100"),
            Decimal("-0"),
            Decimal("1E+2"),
            Decimal("0.000001"),
            {"a": [1, True, None, "x", Decimal("1.10")], "b": {"c": Decimal("1.5")}},
            "строка",
        ],
    )
    def test_round_trip(self, value: JsonValue) -> None:
        loaded = loads(dumps(value))
        assert loaded == value
        assert str(loaded) == str(value)

    def test_number_types(self) -> None:
        assert isinstance(loads(dumps(Decimal("100"))), Decimal)
        assert isinstance(loads(dumps(100)), int)
        # Хеши аудита нормализуют числа, поэтому float -> Decimal не ломает цепочку.
        assert loads(dumps(1.5)) == Decimal("1.5")

    @pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity"), float("nan"), b"x"])
    def test_rejects(self, value: object) -> None:
        with pytest.raises((ValueError, TypeError)):
            dumps(value)  # type: ignore[arg-type]


class TestUtcDateTime:
    column = UtcDateTime()

    def test_round_trip_and_ordering(self) -> None:
        local = datetime(2026, 12, 20, 15, 0, 0, 1, tzinfo=timezone(timedelta(hours=6)))
        stored = self.column.process_bind_param(local, dialect=None)  # type: ignore[arg-type]
        assert stored == "2026-12-20T09:00:00.000001Z"
        restored = self.column.process_result_value(stored, dialect=None)  # type: ignore[arg-type]
        assert restored == local
        assert restored is not None
        assert restored.tzinfo is UTC
        later = self.column.process_bind_param(
            datetime(2026, 12, 20, 10, tzinfo=UTC),
            dialect=None,  # type: ignore[arg-type]
        )
        assert stored is not None
        assert later is not None
        assert stored < later

    def test_rejects_naive(self) -> None:
        with pytest.raises(ValueError, match="naive"):
            self.column.process_bind_param(datetime(2026, 1, 1), dialect=None)  # type: ignore[arg-type]


class TestTokenSigner:
    signer = HmacTokenSigner("secret")

    def test_round_trip_and_determinism(self) -> None:
        token = self.signer.sign(CLAIMS)
        assert self.signer.verify(token) == CLAIMS
        assert self.signer.sign(CLAIMS) == token

    def test_other_secret_rejected(self) -> None:
        with pytest.raises(TokenInvalidError):
            HmacTokenSigner("other").verify(self.signer.sign(CLAIMS))

    def _forge(self, payload: object) -> str:
        body = b64url_encode(json.dumps(payload).encode())
        return f"{body}.{self.signer._mac(body)}"

    @pytest.mark.parametrize(
        "change",
        [
            {"iat": "1"},
            {"exp": True},
            {"exp": 1.5},
            {"jti": ""},
            {"jti": "t" * MAX_TOKEN_LENGTH},
            {"params_hash": "XYZ"},
            {"extra": 1},
        ],
    )
    def test_strict_claims(self, change: dict[str, object]) -> None:
        payload = json.loads(b64url_decode(self.signer.sign(CLAIMS).split(".")[0]))
        payload.update(change)
        with pytest.raises(TokenInvalidError):
            self.signer.verify(self._forge(payload))

    @pytest.mark.parametrize("token", ["", ".", "a.b.c", "x" * (MAX_TOKEN_LENGTH + 1), "@@.@@"])
    def test_malformed(self, token: str) -> None:
        with pytest.raises(TokenInvalidError):
            self.signer.verify(token)

    def test_not_a_json_object(self) -> None:
        with pytest.raises(TokenInvalidError):
            self.signer.verify(self._forge([1, 2]))

    def test_empty_secret(self) -> None:
        with pytest.raises(ValueError, match="secret"):
            HmacTokenSigner("")
