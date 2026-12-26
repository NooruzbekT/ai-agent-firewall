from __future__ import annotations

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class McpSettings(BaseSettings):
    """Только окружение процесса, без `.env`: там ключи систем и администратора."""

    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=False, hide_input_in_errors=True, env_ignore_empty=True
    )

    gateway_base_url: str = Field(default="http://127.0.0.1:8000", pattern=r"^https?://")
    agent_api_key: SecretStr
    gateway_timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("agent_api_key")
    @classmethod
    def _key_present(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value
