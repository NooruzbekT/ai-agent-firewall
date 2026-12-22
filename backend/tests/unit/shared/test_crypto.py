from __future__ import annotations

import math
from decimal import Decimal

import pytest

from aff.shared.crypto import (
    b64url_decode,
    b64url_encode,
    canonical_json,
    constant_time_equals,
    fingerprint,
    hmac_sha256_hex,
    normalize_number,
    sha256_hex,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (100, "100"),
        (100.0, "100"),
        (Decimal("100.00"), "100"),
        (Decimal("1E+2"), "100"),
        (Decimal("0.10"), "0.1"),
        (0.1, "0.1"),
        (-0.0, "0"),
        (Decimal("-0.00"), "0"),
        (-12.50, "-12.5"),
        (10**30, "1" + "0" * 30),
    ],
)
def test_normalize_number(value: int | float | Decimal, expected: str) -> None:
    assert normalize_number(value) == expected


@pytest.mark.parametrize("value", [math.nan, math.inf, Decimal("NaN"), Decimal("-Infinity")])
def test_normalize_number_rejects_non_finite(value: float | Decimal) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        normalize_number(value)


def test_canonical_json_sorts_keys_and_has_no_whitespace() -> None:
    assert canonical_json({"b": 1, "a": {"d": [1, 2], "c": None}}) == (
        '{"a":{"c":null,"d":["1","2"]},"b":"1"}'
    )


def test_canonical_json_equal_numbers_are_equal() -> None:
    assert canonical_json({"amount": 100}) == canonical_json({"amount": Decimal("100.00")})
    assert canonical_json({"amount": 100}) == canonical_json({"amount": 100.0})


def test_canonical_json_keeps_bool_distinct_from_number() -> None:
    assert canonical_json({"x": True}) == '{"x":true}'
    assert canonical_json({"x": True}) != canonical_json({"x": 1})


def test_canonical_json_strips_strings_by_default() -> None:
    assert canonical_json({"to": "  ACC-1002 "}) == canonical_json({"to": "ACC-1002"})
    assert canonical_json({"to": " ACC "}, strip_strings=False) == '{"to":" ACC "}'


def test_canonical_json_keeps_unicode_readable() -> None:
    assert canonical_json({"memo": "перевод"}) == '{"memo":"перевод"}'


@pytest.mark.parametrize("value", [{1: "a"}, {"a": object()}, {"a": b"bytes"}])
def test_canonical_json_rejects_unsupported(value: object) -> None:
    with pytest.raises(TypeError):
        canonical_json(value)


def test_fingerprint_is_sha256_of_canonical_json() -> None:
    value = {"b": 2, "a": 1}
    assert fingerprint(value) == sha256_hex(canonical_json(value))
    assert len(fingerprint(value)) == 64


def test_hmac_known_vector() -> None:
    # RFC 4231, тест-кейс 2
    assert hmac_sha256_hex("Jefe", "what do ya want for nothing?") == (
        "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
    )


@pytest.mark.parametrize("data", [b"", b"f", b"fo", b"foo", b"\xff\xfe\x00", bytes(range(256))])
def test_b64url_roundtrip(data: bytes) -> None:
    encoded = b64url_encode(data)
    assert "=" not in encoded
    assert b64url_decode(encoded) == data


@pytest.mark.parametrize("text", ["ab+c", "ab/c", "abc=", "a b", "a"])
def test_b64url_decode_is_strict(text: str) -> None:
    with pytest.raises(ValueError, match="base64url"):
        b64url_decode(text)


def test_constant_time_equals() -> None:
    assert constant_time_equals("abc", b"abc")
    assert not constant_time_equals("abc", "abd")


@pytest.mark.parametrize(("canonical", "alias"), [("AA", "AB"), ("QQ", "QR"), ("QUI", "QUJ")])
def test_b64url_decode_rejects_non_canonical(canonical: str, alias: str) -> None:
    assert b64url_decode(canonical)
    with pytest.raises(ValueError, match="non-canonical"):
        b64url_decode(alias)


@pytest.mark.parametrize("value", [Decimal("1E+101"), Decimal("1E-101"), Decimal("1E+100000000")])
def test_normalize_number_bounds_exponent(value: Decimal) -> None:
    with pytest.raises(ValueError, match="out of range"):
        normalize_number(value)


def test_lone_surrogate_is_value_error() -> None:
    with pytest.raises(ValueError, match="unicode"):
        canonical_json({"memo": "\ud800"})


def test_typed_mode_keeps_numbers_distinct_from_strings() -> None:
    def typed(v: object) -> str:
        return canonical_json(v, strip_strings=False, numbers_as_strings=False)

    assert typed({"b": Decimal("100.00"), "a": [1, "1", True, None]}) == (
        '{"a":[1,"1",true,null],"b":100}'
    )
    assert typed({"amount": 100}) != typed({"amount": "100"})
    assert typed({"amount": 100}) == typed({"amount": 100.0})
