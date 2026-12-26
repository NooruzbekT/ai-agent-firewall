from __future__ import annotations

import pytest

from aff.mocks.common.settings import load_settings

NAME = "MOCK_REQUIRE_GATEWAY_SIGNATURE"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, False),
        ("", True),
        (" ", True),
        ("True", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        (" false ", False),
        ("0", False),
        ("NO", False),
        ("off", False),
    ],
)
def test_signature_flag(monkeypatch: pytest.MonkeyPatch, value: str | None, expected: bool) -> None:
    monkeypatch.setenv("BANK_API_KEY", "k")
    monkeypatch.setenv("GATEWAY_SIGNING_SECRET", "s")
    monkeypatch.delenv(NAME, raising=False)
    if value is not None:
        monkeypatch.setenv(NAME, value)

    assert load_settings("BANK").require_signature is expected


@pytest.mark.parametrize("value", ["ture", "2", "disabled"])
def test_signature_flag_typo_is_refused(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("BANK_API_KEY", "k")
    monkeypatch.setenv(NAME, value)

    with pytest.raises(ValueError, match=f"{NAME} must be true or false"):
        load_settings("BANK")
