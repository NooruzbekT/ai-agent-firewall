from __future__ import annotations

import math
import re
from decimal import Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_ABS = Decimal(10) ** 15
_AMOUNT_RE = re.compile(r"^[+-]?[0-9]+(\.[0-9]+)?$")


class MoneyError(ValueError):
    pass


def parse_money(value: object) -> Decimal:
    """Ровно два знака после запятой; больше значащих цифр — отказ, без округления."""
    if isinstance(value, bool):
        raise MoneyError("bool is not an amount")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise MoneyError("amount must be finite")
        dec = Decimal(repr(value))
    elif isinstance(value, str):
        text = value.strip()
        if not _AMOUNT_RE.fullmatch(text):
            raise MoneyError(f"not a plain decimal amount: {value!r}")
        dec = Decimal(text)
    else:
        raise MoneyError(f"unsupported amount type: {type(value).__name__}")

    if not dec.is_finite():
        raise MoneyError("amount must be finite")
    if abs(dec) >= MAX_ABS:
        raise MoneyError("amount out of range")
    quantized = dec.quantize(CENT)
    if quantized != dec:
        raise MoneyError("more than two decimal places")
    return ZERO if quantized.is_zero() else quantized


def format_money(value: Decimal) -> str:
    quantized = value.quantize(CENT)
    return "0.00" if quantized.is_zero() else format(quantized, "f")
