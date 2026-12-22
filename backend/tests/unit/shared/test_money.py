from __future__ import annotations

from decimal import Decimal

import pytest

from aff.shared.money import MoneyError, format_money, parse_money


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (100, Decimal("100.00")),
        ("100", Decimal("100.00")),
        (" 99.9 ", Decimal("99.90")),
        (12.34, Decimal("12.34")),
        (Decimal("0.5"), Decimal("0.50")),
        ("100.100", Decimal("100.10")),
        ("-5", Decimal("-5.00")),
        ("+7.5", Decimal("7.50")),
    ],
)
def test_parse_money_accepts(value: object, expected: Decimal) -> None:
    result = parse_money(value)
    assert result == expected
    assert result.as_tuple().exponent == -2


@pytest.mark.parametrize(
    "value",
    ["0.001", 0.1 + 0.2, "abc", "", True, None, [1], "NaN", "Infinity", float("inf"), "1e15"],
)
def test_parse_money_rejects(value: object) -> None:
    with pytest.raises(MoneyError):
        parse_money(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(Decimal("100"), "100.00"), (Decimal("0.5"), "0.50"), (Decimal("-0.00"), "0.00")],
)
def test_format_money(value: Decimal, expected: str) -> None:
    assert format_money(value) == expected


@pytest.mark.parametrize("value", ["1_000", "\u0661\u0660\u0660", "+ 5", "5.", ".5", "1e3"])
def test_parse_money_requires_plain_ascii_decimal(value: str) -> None:
    with pytest.raises(MoneyError):
        parse_money(value)


@pytest.mark.parametrize("value", ["-0", "-0.00", Decimal("-0")])
def test_parse_money_drops_negative_zero(value: object) -> None:
    assert str(parse_money(value)) == "0.00"


def test_format_money_negative_rounding_to_zero() -> None:
    assert format_money(Decimal("-0.001")) == "0.00"
