from __future__ import annotations

from pydantic import BaseModel, ConfigDict, JsonValue


class ApiModel(BaseModel):
    """Поля со значением по умолчанию в ответе присутствуют всегда: в схеме ответа они
    обязательные, и сгенерированный клиент не получает лишних `?`."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class ErrorBody(ApiModel):
    code: str
    message: str
    details: dict[str, JsonValue]
    request_id: str | None = None


class ErrorView(ApiModel):
    error: ErrorBody
