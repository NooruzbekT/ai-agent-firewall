from __future__ import annotations

import pytest

from aff.shared.text import valid_unicode, visible_line, visible_text


@pytest.mark.parametrize("ch", ["\x01", "\u202e", "\u200b", "\u2028", "\u034f", "\u3164", "\u2800"])
def test_hidden_characters_are_rejected(ch: str) -> None:
    with pytest.raises(ValueError, match="invisible"):
        visible_text(f"a{ch}b")


@pytest.mark.parametrize("text", ["ACC-1002", "Café über", "Перевод по счёту №5", "a b"])
def test_ordinary_text_passes(text: str) -> None:
    assert visible_text(text) == text


def test_free_text_folds_line_breaks_into_spaces() -> None:
    assert visible_line("pay\nthe\r\n  invoice\t\u2028now") == "pay the invoice now"


def test_free_text_still_rejects_bidi() -> None:
    with pytest.raises(ValueError, match="invisible"):
        visible_line("ok\n\u202eparams:")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a\ud83d", "a\ufffd"),
        ("\ude00b", "\ufffdb"),
        ("\ud83d\ude00", "\U0001f600"),
        ("Счёт", "Счёт"),
    ],
)
def test_lone_surrogates_are_replaced(value: str, expected: str) -> None:
    assert valid_unicode(value) == expected
