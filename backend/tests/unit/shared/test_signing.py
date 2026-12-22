from __future__ import annotations

import pytest

from aff.shared.crypto import sha256_hex
from aff.shared.signing import sign_request, signing_string, verify_request_signature

ARGS = ("bank", "POST", "/transfers?dry_run=true", "1700000000", "nonce-1", b'{"amount":"1.00"}')


def test_signing_string_layout() -> None:
    assert signing_string(*ARGS) == (
        f"bank\nPOST\n/transfers?dry_run=true\n1700000000\nnonce-1\n{sha256_hex(ARGS[5])}"
    )


def test_method_is_case_insensitive() -> None:
    assert sign_request("s", "bank", "post", *ARGS[2:]) == sign_request("s", *ARGS)


def test_valid_signature_verifies() -> None:
    assert verify_request_signature("s", sign_request("s", *ARGS), *ARGS)


@pytest.mark.parametrize(
    "tampered",
    [
        ("crm", *ARGS[1:]),
        ("bank", "GET", *ARGS[2:]),
        ("bank", "POST", "/transfers", *ARGS[3:]),
        ("bank", "POST", ARGS[2], "1700000001", *ARGS[4:]),
        ("bank", "POST", ARGS[2], ARGS[3], "nonce-2", ARGS[5]),
        (*ARGS[:5], b'{"amount":"9.00"}'),
    ],
)
def test_any_change_breaks_signature(tampered: tuple[str, str, str, str, str, bytes]) -> None:
    assert not verify_request_signature("s", sign_request("s", *ARGS), *tampered)


def test_other_secret_fails() -> None:
    assert not verify_request_signature("other", sign_request("s", *ARGS), *ARGS)
