from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi.responses import JSONResponse

from aff.mocks.common.db import transaction
from aff.mocks.common.errors import MockError
from aff.shared.crypto import fingerprint

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
MAX_KEY_LENGTH = 255

type Handler = Callable[[], tuple[int, dict[str, object]]]


def request_fingerprint(method: str, target: str, payload: object) -> str:
    return fingerprint({"method": method, "target": target, "body": payload})


def run_idempotent(
    conn: sqlite3.Connection, key: str | None, request_fp: str, handler: Handler
) -> JSONResponse:
    """`handler` выполняется в одной транзакции записи; 2xx-результат сохраняется под `key`.

    Тот же ключ + тот же запрос -> сохранённый ответ; тот же ключ + другой запрос -> 422.
    Ошибки не сохраняются, поэтому повтор после сбоя исполняется заново.
    """
    if key is not None and not 0 < len(key) <= MAX_KEY_LENGTH:
        raise MockError(422, "validation_error", "Invalid Idempotency-Key")
    with transaction(conn):
        if key is not None:
            row = conn.execute(
                "SELECT fingerprint, status_code, body FROM idempotency_keys WHERE key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                if row["fingerprint"] != request_fp:
                    raise MockError(
                        422,
                        "idempotency_key_reused",
                        "Idempotency-Key was already used with a different request",
                    )
                return JSONResponse(
                    json.loads(row["body"]),
                    status_code=row["status_code"],
                    headers={REPLAYED_HEADER: "true"},
                )
        status, body = handler()
        if key is not None and 200 <= status < 300:
            conn.execute(
                "INSERT INTO idempotency_keys (key, fingerprint, status_code, body, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, request_fp, status, json.dumps(body), datetime.now(UTC).isoformat()),
            )
    return JSONResponse(body, status_code=status)
