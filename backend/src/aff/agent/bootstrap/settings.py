from __future__ import annotations

from typing import Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from aff.agent.domain.limits import (
    DEFAULT_MAX_STEPS,
    DEFAULT_RUN_TIMEOUT_SECONDS,
    DEFAULT_WAIT_SECONDS,
    MAX_WAIT_SECONDS,
)
from aff.shared.logging import check_level

DEFAULT_BYPASS_TARGETS = (
    "http://bank-mock:9001/accounts,http://crm-mock:9002/customers,"
    "http://127.0.0.1:9001/accounts,http://127.0.0.1:9002/customers"
)


class AgentSettings(BaseSettings):
    """Без ключей целевых систем: агент ходит только в шлюз."""

    # Незаданную переменную Compose передаёт пустой: `${VAR:-}`.
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=False, hide_input_in_errors=True, env_ignore_empty=True
    )

    gateway_base_url: str = "http://gateway:8000"
    agent_api_key: SecretStr
    agent_operator_key: SecretStr
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "gemini-3.5-flash-lite"
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    gateway_timeout_seconds: float = Field(default=30.0, gt=0)
    max_steps: int = Field(default=DEFAULT_MAX_STEPS, ge=1, le=50)
    approval_poll_seconds: float = Field(default=2.0, gt=0)
    approval_wait_seconds: int = Field(default=DEFAULT_WAIT_SECONDS, ge=1, le=MAX_WAIT_SECONDS)
    run_timeout_seconds: float = Field(default=DEFAULT_RUN_TIMEOUT_SECONDS, gt=0)
    bypass_targets: str = DEFAULT_BYPASS_TARGETS
    log_level: str = "INFO"

    @field_validator("agent_api_key", "agent_operator_key")
    @classmethod
    def _key_present(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("AGENT_API_KEY and AGENT_OPERATOR_KEY must not be empty")
        return value

    @model_validator(mode="after")
    def _keys_differ(self) -> Self:
        # Ключом шлюза нельзя управлять агентом, и наоборот.
        if self.agent_operator_key.get_secret_value() == self.agent_api_key.get_secret_value():
            raise ValueError("AGENT_OPERATOR_KEY must differ from AGENT_API_KEY")
        return self

    @field_validator("log_level")
    @classmethod
    def _log_level(cls, value: str) -> str:
        return check_level(value)

    @field_validator("bypass_targets")
    @classmethod
    def _targets_are_urls(cls, value: str) -> str:
        for target in cls.split(value):
            if not target.startswith(("http://", "https://")):
                raise ValueError("BYPASS_TARGETS: every target must be an http(s) URL")
        return value

    @staticmethod
    def split(raw: str) -> tuple[str, ...]:
        return tuple(t.strip() for t in raw.split(",") if t.strip())

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.get_secret_value().strip())
