from __future__ import annotations

import json

import pytest
import structlog

from aff.shared.logging import (
    REDACTED,
    configure_logging,
    get_logger,
    is_sensitive_key,
    redact_secrets,
)


@pytest.mark.parametrize(
    "key",
    ["token", "access_token", "X-Agent-Key", "x_admin_key", "bank_api_key", "TOKEN_SECRET",
     "Authorization", "password", "Cookie", "X-Gateway-Signature"],
)  # fmt: skip
def test_sensitive_keys(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize(
    "key", ["jti", "token_expires_at", "idempotency_key", "intent_id", "amount", "event"]
)
def test_non_sensitive_keys(key: str) -> None:
    assert not is_sensitive_key(key)


def test_redacts_nested_structures_without_mutating_input() -> None:
    headers = {"Authorization": "Bearer s3cr3t", "Accept": "json"}
    event = {
        "event": "upstream_call",
        "headers": headers,
        "calls": [{"api_key": "k1", "status": 200}],
        "jti": "tok_1",
        "token": "raw.token.value",
    }
    out = redact_secrets(None, "info", event)
    assert out["headers"] == {"Authorization": REDACTED, "Accept": "json"}
    assert out["calls"] == [{"api_key": REDACTED, "status": 200}]
    assert out["token"] == REDACTED
    assert out["jti"] == "tok_1"
    assert out["event"] == "upstream_call"
    assert headers["Authorization"] == "Bearer s3cr3t"


def test_configured_logger_writes_redacted_json(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    try:
        get_logger("t").info("upstream_call", api_key="k-123", headers={"Authorization": "B"})
        get_logger("t").debug("hidden", api_key="k-456")
    finally:
        structlog.reset_defaults()
    (line,) = capsys.readouterr().out.splitlines()
    record = json.loads(line)
    assert record["event"] == "upstream_call"
    assert record["api_key"] == REDACTED
    assert record["headers"] == {"Authorization": REDACTED}
    assert "k-123" not in line
