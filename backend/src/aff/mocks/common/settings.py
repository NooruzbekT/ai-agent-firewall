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


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def load_settings(prefix: str) -> MockSettings:
    """Окружение: `<PREFIX>_API_KEY`, `<PREFIX>_DB_PATH`, `MOCK_*`, `GATEWAY_SIGNING_SECRET`."""
    env = os.environ
    return MockSettings(
        service=prefix.lower(),
        api_key=env.get(f"{prefix}_API_KEY", ""),
        db_path=env.get(f"{prefix}_DB_PATH", f"data/{prefix.lower()}-mock.db"),
        require_signature=_flag(env.get("MOCK_REQUIRE_GATEWAY_SIGNATURE")),
        signing_secret=env.get("GATEWAY_SIGNING_SECRET", ""),
        timeout_delay_seconds=float(env.get("MOCK_TIMEOUT_DELAY_SECONDS", "30")),
        slow_delay_seconds=float(env.get("MOCK_SLOW_DELAY_SECONDS", "2")),
    )
