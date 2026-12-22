from __future__ import annotations

import sqlite3

from fastapi import Request

from aff.mocks.common.errors import MockError
from aff.mocks.common.security_events import SecurityReason, record_security_event
from aff.mocks.common.settings import MockSettings
from aff.shared.crypto import constant_time_equals

_BEARER = "bearer "


def check_bearer(conn: sqlite3.Connection, request: Request, settings: MockSettings) -> None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith(_BEARER) or not header[len(_BEARER) :].strip():
        record_security_event(conn, SecurityReason.MISSING_API_KEY, request)
        raise MockError(401, "unauthorized", "API key is required")
    if not constant_time_equals(header[len(_BEARER) :].strip(), settings.api_key):
        record_security_event(conn, SecurityReason.INVALID_API_KEY, request)
        raise MockError(401, "unauthorized", "Invalid API key")
