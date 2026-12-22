from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.errors import (
    InvalidStateError,
    TokenAlreadyUsedError,
    TokenExpiredError,
    TokenRevokedError,
)
from aff.gateway.domain.value_objects.enums import TokenStatus
from tests.fakes.system import FixedClock


def test_issue(token: IntentToken) -> None:
    assert token.status is TokenStatus.ISSUED
    assert token.used_at is None


def test_issue_rejects_non_positive_ttl(token: IntentToken, clock: FixedClock) -> None:
    with pytest.raises(ValueError, match="expire after"):
        IntentToken.issue(
            jti="tok_x",
            intent_id="int_x",
            params_hash=token.params_hash,
            now=clock.now(),
            expires_at=clock.now(),
        )


def test_fresh_token_is_usable(token: IntentToken, clock: FixedClock) -> None:
    token.assert_usable(clock.now())


def test_use_once(token: IntentToken, clock: FixedClock) -> None:
    token.use(clock.now())
    assert token.status is TokenStatus.USED
    assert token.used_at == clock.now()
    with pytest.raises(TokenAlreadyUsedError):
        token.assert_usable(clock.now())
    with pytest.raises(InvalidStateError):
        token.use(clock.now())


def test_revoked_token_unusable(token: IntentToken, clock: FixedClock) -> None:
    token.revoke("params_mismatch")
    assert token.revoked_reason == "params_mismatch"
    with pytest.raises(TokenRevokedError):
        token.assert_usable(clock.now())


def test_expired_by_time(token: IntentToken, clock: FixedClock) -> None:
    clock.advance(119)
    token.assert_usable(clock.now())
    clock.advance(1)
    with pytest.raises(TokenExpiredError):
        token.assert_usable(clock.now())


def test_expired_by_status(token: IntentToken, clock: FixedClock) -> None:
    token.expire()
    with pytest.raises(TokenExpiredError):
        token.assert_usable(clock.now())


def test_used_reported_before_expired(token: IntentToken, clock: FixedClock) -> None:
    token.use(clock.now())
    clock.advance(timedelta(hours=1).total_seconds())
    with pytest.raises(TokenAlreadyUsedError):
        token.assert_usable(clock.now())


def test_revoked_reported_before_expired(token: IntentToken, clock: FixedClock) -> None:
    token.revoke("params_mismatch")
    clock.advance(timedelta(hours=1).total_seconds())
    with pytest.raises(TokenRevokedError):
        token.assert_usable(clock.now())


@pytest.mark.parametrize("status", [TokenStatus.USED, TokenStatus.REVOKED, TokenStatus.EXPIRED])
def test_only_issued_can_change(token: IntentToken, clock: FixedClock, status: TokenStatus) -> None:
    token.status = status
    with pytest.raises(InvalidStateError):
        token.use(clock.now())
    with pytest.raises(InvalidStateError):
        token.revoke("x")
    with pytest.raises(InvalidStateError):
        token.expire()
    assert token.status is status


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        ("used", TokenAlreadyUsedError),
        ("revoked", TokenRevokedError),
        ("expired", TokenExpiredError),
    ],
)
def test_string_status_from_storage_is_coerced(
    token: IntentToken, clock: FixedClock, raw: str, error: type[Exception]
) -> None:
    restored = replace(token, status=raw)  # type: ignore[arg-type]
    assert restored.status is TokenStatus(raw)
    with pytest.raises(error):
        restored.assert_usable(clock.now())


def test_unknown_status_rejected(token: IntentToken) -> None:
    with pytest.raises(ValueError, match="bogus"):
        replace(token, status="bogus")  # type: ignore[arg-type]
