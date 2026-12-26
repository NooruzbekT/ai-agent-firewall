from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MockSettings:
    service: str
    api_key: str
    db_path: str
    require_signature: bool = False
    signing_secret: str = ""
    signature_window_seconds: int = 30
    timeout_delay_seconds: float = 30.0
    slow_delay_seconds: float = 2.0

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError(f"{self.service}: API key is required")
        if self.require_signature and not self.signing_secret:
            raise ValueError(
                f"{self.service}: signature required but GATEWAY_SIGNING_SECRET is empty"
            )


def _flag(name: str) -> bool:
    """Пустое значение включает, как `${VAR:-true}` в Compose."""
    value = os.environ.get(name, "false").strip().lower() or "true"
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


def load_settings(prefix: str) -> MockSettings:
    env = os.environ
    return MockSettings(
        service=prefix.lower(),
        api_key=env.get(f"{prefix}_API_KEY", ""),
        db_path=env.get(f"{prefix}_DB_PATH", f"data/{prefix.lower()}-mock.db"),
        require_signature=_flag("MOCK_REQUIRE_GATEWAY_SIGNATURE"),
        signing_secret=env.get("GATEWAY_SIGNING_SECRET", ""),
        timeout_delay_seconds=float(env.get("MOCK_TIMEOUT_DELAY_SECONDS", "30")),
        slow_delay_seconds=float(env.get("MOCK_SLOW_DELAY_SECONDS", "2")),
    )
