from __future__ import annotations

import sqlite3

from fastapi import Request

from aff.mocks.common.errors import MockError
from aff.mocks.common.security_events import (
    SecurityReason,
    record_security_event,
    request_target,
)
from aff.mocks.common.settings import MockSettings
from aff.shared.signing import (
    NONCE_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    verify_request_signature,
)


def _reject(conn: sqlite3.Connection, request: Request, reason: SecurityReason) -> MockError:
    record_security_event(conn, reason, request)
    return MockError(403, "invalid_signature", "Request is not signed by the gateway")


def check_signature(
    conn: sqlite3.Connection,
    request: Request,
    body: bytes,
    settings: MockSettings,
    now: float,
) -> None:
    signature = request.headers.get(SIGNATURE_HEADER)
    timestamp = request.headers.get(TIMESTAMP_HEADER)
    nonce = request.headers.get(NONCE_HEADER)
    if not signature or not timestamp or not nonce:
        raise _reject(conn, request, SecurityReason.MISSING_SIGNATURE)
    try:
        ts = int(timestamp)
    except ValueError:
        raise _reject(conn, request, SecurityReason.INVALID_SIGNATURE) from None
    if abs(now - ts) > settings.signature_window_seconds:
        raise _reject(conn, request, SecurityReason.STALE_SIGNATURE)
    if not verify_request_signature(
        settings.signing_secret,
        signature,
        settings.service,
        request.method,
        request_target(request),
        timestamp,
        nonce,
        body,
    ):
        raise _reject(conn, request, SecurityReason.INVALID_SIGNATURE)

    # Nonce записывается только после проверки подписи: поддельный запрос не может его сжечь.
    conn.execute(
        "DELETE FROM nonces WHERE seen_at < ?", (now - 2 * settings.signature_window_seconds,)
    )
    try:
        conn.execute("INSERT INTO nonces (nonce, seen_at) VALUES (?, ?)", (nonce, now))
    except sqlite3.IntegrityError:
        raise _reject(conn, request, SecurityReason.REPLAYED_NONCE) from None
