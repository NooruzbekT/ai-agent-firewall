from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")
MAX_ABS_EXPONENT = 100


def normalize_number(value: int | float | Decimal) -> str:
    """Десятичная строка без экспоненты и хвостовых нулей: 100 == 100.0 == 100.00 -> "100"."""
    if isinstance(value, bool):
        raise TypeError("bool is not a number")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        dec = Decimal(repr(value))
    else:
        dec = Decimal(value)
    if not dec.is_finite():
        raise ValueError("non-finite number")
    if dec.is_zero():
        return "0"
    # Ограничивает развёрнутую строку: иначе 1E+100000000 дал бы 100 МБ.
    if abs(dec.adjusted()) > MAX_ABS_EXPONENT:
        raise ValueError("number out of range")
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _encode_str(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("string is not valid unicode") from exc
    return json.dumps(value, ensure_ascii=False)


def _encode(value: object, strip_strings: bool, numbers_as_strings: bool) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _encode_str(value.strip() if strip_strings else value)
    if isinstance(value, int | float | Decimal):
        number = normalize_number(value)
        return json.dumps(number) if numbers_as_strings else number
    if isinstance(value, Mapping):
        items: list[tuple[str, object]] = []
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"object keys must be str, got {type(key).__name__}")
            items.append((key, item))
        items.sort(key=lambda kv: kv[0])
        body = ",".join(
            f"{_encode_str(k)}:{_encode(v, strip_strings, numbers_as_strings)}" for k, v in items
        )
        return "{" + body + "}"
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return "[" + ",".join(_encode(v, strip_strings, numbers_as_strings) for v in value) + "]"
    raise TypeError(f"unsupported type for canonical JSON: {type(value).__name__}")


def canonical_json(
    value: object, *, strip_strings: bool = True, numbers_as_strings: bool = True
) -> str:
    """Ключи отсортированы, без пробелов, числа нормализованы.

    По умолчанию — форма хеша params: числа становятся JSON-строками, поэтому 100 и "100"
    равны; params хешируются только после валидации схемой, фиксирующей тип каждого поля.
    Цепочка аудита передаёт strip_strings=False, numbers_as_strings=False, чтобы правка
    пробелов и типов ломала цепочку.
    """
    return _encode(value, strip_strings, numbers_as_strings)


def sha256_hex(data: str | bytes) -> str:
    raw = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def fingerprint(value: object) -> str:
    return sha256_hex(canonical_json(value))


def hmac_sha256(key: str | bytes, message: str | bytes) -> bytes:
    raw_key = key.encode() if isinstance(key, str) else key
    raw_msg = message.encode() if isinstance(message, str) else message
    return hmac.new(raw_key, raw_msg, hashlib.sha256).digest()


def hmac_sha256_hex(key: str | bytes, message: str | bytes) -> str:
    return hmac_sha256(key, message).hex()


def constant_time_equals(a: str | bytes, b: str | bytes) -> bool:
    raw_a = a.encode() if isinstance(a, str) else a
    raw_b = b.encode() if isinstance(b, str) else b
    return hmac.compare_digest(raw_a, raw_b)


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    """Строгий и канонический: у строки байтов ровно одна допустимая кодировка."""
    if not _B64URL_RE.fullmatch(text) or len(text) % 4 == 1:
        raise ValueError("invalid base64url")
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64url") from exc
    if b64url_encode(raw) != text:
        raise ValueError("non-canonical base64url")
    return raw
