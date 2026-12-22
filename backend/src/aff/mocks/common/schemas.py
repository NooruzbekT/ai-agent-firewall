from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import BeforeValidator

from aff.shared.money import parse_money

Money = Annotated[Decimal, BeforeValidator(parse_money)]


def to_cents(value: Decimal) -> int:
    return int(value * 100)


def from_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole}.{frac:02d}"
