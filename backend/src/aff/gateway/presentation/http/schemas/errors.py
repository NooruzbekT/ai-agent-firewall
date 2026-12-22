from __future__ import annotations

from pydantic import BaseModel, JsonValue


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, JsonValue]
    request_id: str | None = None


class ErrorView(BaseModel):
    error: ErrorBody
