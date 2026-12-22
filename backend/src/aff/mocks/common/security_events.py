from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from enum import StrEnum

from fastapi import Request


class SecurityReason(StrEnum):
    MISSING_API_KEY = "missing_api_key"
    INVALID_API_KEY = "invalid_api_key"
    MISSING_SIGNATURE = "missing_signature"
    INVALID_SIGNATURE = "invalid_signature"
    STALE_SIGNATURE = "stale_signature"
    REPLAYED_NONCE = "replayed_nonce"


def request_target(request: Request) -> str:
    """Сырой (ещё percent-encoded) путь с query: ровно те байты, что подписал шлюз."""
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if raw_path else request.url.path
    query = request.scope.get("query_string", b"").decode("latin-1")
    return f"{path}?{query}" if query else path


def record_security_event(
    conn: sqlite3.Connection, reason: SecurityReason, request: Request
) -> None:
    conn.execute(
        "INSERT INTO security_events (ts, reason, method, path, client) VALUES (?, ?, ?, ?, ?)",
        (
            datetime.now(UTC).isoformat(),
            str(reason),
            request.method,
            request_target(request),
            request.client.host if request.client else None,
        ),
    )


def list_security_events(
    conn: sqlite3.Connection, after_id: int, limit: int
) -> list[dict[str, object]]:
    rows = conn.execute(
        "SELECT id, ts, reason, method, path, client FROM security_events "
        "WHERE id > ? ORDER BY id LIMIT ?",
        (after_id, limit),
    ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "ts": row["ts"],
            "reason": row["reason"],
            "method": row["method"],
            "path": row["path"],
            "client": row["client"],
        }
        for row in rows
    ]
