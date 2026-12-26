from __future__ import annotations

import re
from datetime import timedelta, timezone, tzinfo
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from aff.gateway.application.retry import FINISH_DELAYS
from aff.shared.logging import check_level

# Самый длинный откат (bank.transfer): 2 чтения до, компенсация, 2 чтения после.
LONGEST_CALL_CHAIN = 5

DEFAULT_AGENT_ID = "demo-agent"
DB_DRIVER = "sqlite+aiosqlite"


def parse_agent_keys(raw: str) -> dict[str, str]:
    """`id1:key1,id2:key2,bare` -> {key: agent_id}; голый ключ принадлежит DEFAULT_AGENT_ID."""
    keys: dict[str, str] = {}
    for number, item in enumerate((part.strip() for part in raw.split(",")), start=1):
        if not item:
            continue
        agent_id, sep, key = item.partition(":")
        if not sep:
            agent_id, key = DEFAULT_AGENT_ID, item
        agent_id, key = agent_id.strip(), key.strip()
        if not agent_id or not key:
            # Номер, а не текст записи: в ней может быть ключ.
            raise ValueError(f"malformed AGENT_API_KEYS entry #{number}")
        if key in keys:
            raise ValueError("duplicate key in AGENT_API_KEYS")
        keys[key] = agent_id
    return keys


def parse_chat_ids(raw: str) -> frozenset[int]:
    """Каждый id — и чат для уведомлений, и пользователь, которому разрешено решать; они
    совпадают только в личных чатах, поэтому id групп (отрицательные) отклоняются."""
    ids: set[int] = set()
    for number, item in enumerate((part.strip() for part in raw.split(",")), start=1):
        if not item:
            continue
        try:
            chat_id = int(item)
        except ValueError:
            # Номер, а не текст записи: сюда могли вставить токен бота.
            raise ValueError(f"entry #{number} is not a number") from None
        if chat_id <= 0:
            raise ValueError("group chats are not supported")
        ids.add(chat_id)
    return frozenset(ids)


def parse_utc_offset(raw: str) -> tzinfo | None:
    """`+06:00`; пусто — пояс машины шлюза. Не имя пояса: в Windows нет базы поясов."""
    if not raw.strip():
        return None
    match = re.fullmatch(r"([+-])(\d{2}):([0-5]\d)", raw.strip())
    if match is None or int(match[2]) > 14:
        raise ValueError("must look like +06:00")
    offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
    return timezone(-offset if match[1] == "-" else offset)


def parse_public_url(raw: str) -> str | None:
    """Telegram отклоняет сообщение целиком, если в адресе кнопки имя без точки (`localhost`)."""
    url = raw.strip().rstrip("/")
    if not url:
        return None
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or "." not in host or host.startswith("127."):
        raise ValueError("must be an http(s) address reachable from the phone, not localhost")
    return url


# Ключ журнала живёт дольше токенов: подбор слабого ключа даёт право переписать историю.
MIN_AUDIT_SECRET = 32
# Вне демо: значения из .env.example короче, поэтому не пройдут.
MIN_SECRET = 32


class GatewaySettings(BaseSettings):
    """Base URL и ключи коннекторов здесь не задаются: манифест называет переменные окружения."""

    # hide_input_in_errors: иначе ValidationError печатает значения env мимо SecretStr.
    # env_ignore_empty: незаданную переменную Compose передаёт пустой (`${VAR:-}`).
    model_config = SettingsConfigDict(
        extra="ignore", case_sensitive=False, hide_input_in_errors=True, env_ignore_empty=True
    )

    token_secret: SecretStr
    audit_secret: SecretStr
    token_ttl_seconds: int = Field(default=120, gt=0)
    approval_ttl_seconds: int = Field(default=600, gt=0)
    taint_ttl_seconds: int = Field(default=900, gt=0)
    agent_api_keys: SecretStr
    admin_api_key: SecretStr
    gateway_signing_secret: SecretStr = SecretStr("")
    demo_mode: bool = False
    gateway_database_url: str = "sqlite+aiosqlite:///data/gateway.db"
    audit_anchor_path: Path = Path("data/audit-anchors.log")
    audit_anchor_interval_seconds: float = Field(default=60.0, gt=0)
    audit_check_interval_seconds: float = Field(default=60.0, gt=0)
    audit_full_check_interval_seconds: float = Field(default=600.0, gt=0)
    # Всплеск с запасом на параллельные запуски агента и опрос ожидающих заявок.
    agent_rate_per_second: float = Field(default=20.0, gt=0)
    agent_rate_burst: int = Field(default=100, ge=1)
    policies_path: Path = Path("config/policies.yaml")
    connectors_dir: Path = Path("config/connectors")
    connector_timeout_seconds: float = Field(default=5.0, gt=0)
    log_level: str = "INFO"
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_admin_chat_ids: str = ""
    # Сверка карточек с заявками; решения и новые заявки её будят сразу.
    telegram_sync_interval_seconds: float = Field(default=3.0, gt=0)
    telegram_utc_offset: str = ""
    # За сколько до истечения напомнить о заявке; 0 — не напоминать.
    approval_reminder_seconds: int = Field(default=180, ge=0)
    dashboard_public_url: str = ""
    background_jobs: bool = True
    expire_interval_seconds: float = Field(default=5.0, gt=0)
    reconcile_interval_seconds: float = Field(default=10.0, gt=0)
    reconcile_stuck_after_seconds: float = Field(default=60.0, gt=0)
    reconcile_max_age_seconds: float = Field(default=600.0, gt=0)
    security_events_interval_seconds: float = Field(default=5.0, gt=0)
    # 0 — без сводок в Telegram; события всё равно пишутся в журнал.
    bypass_alert_interval_seconds: float = Field(default=300.0, ge=0)

    @field_validator("token_secret", "audit_secret", "admin_api_key")
    @classmethod
    def _not_empty(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("must not be empty")
        return value

    @field_validator("audit_secret")
    @classmethod
    def _audit_key_strength(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_AUDIT_SECRET:
            raise ValueError(f"must be at least {MIN_AUDIT_SECRET} characters")
        return value

    @field_validator("agent_api_keys")
    @classmethod
    def _agent_keys(cls, value: SecretStr) -> SecretStr:
        if not parse_agent_keys(value.get_secret_value()):
            raise ValueError("at least one agent key is required")
        return value

    @field_validator("gateway_database_url")
    @classmethod
    def _database_url(cls, value: str) -> str:
        try:
            driver = make_url(value).drivername
        except ArgumentError:
            driver = ""
        if driver != DB_DRIVER:
            raise ValueError(f"must look like {DB_DRIVER}:///data/gateway.db")
        return value

    @field_validator("log_level")
    @classmethod
    def _log_level(cls, value: str) -> str:
        return check_level(value)

    @field_validator("telegram_admin_chat_ids")
    @classmethod
    def _chat_ids(cls, value: str) -> str:
        parse_chat_ids(value)
        return value

    @field_validator("telegram_utc_offset")
    @classmethod
    def _utc_offset(cls, value: str) -> str:
        parse_utc_offset(value)
        return value

    @field_validator("dashboard_public_url")
    @classmethod
    def _public_url(cls, value: str) -> str:
        return parse_public_url(value) or ""

    @model_validator(mode="after")
    def _admin_key_is_not_an_agent_key(self) -> GatewaySettings:
        # Иначе агент мог бы одобрять собственные заявки.
        if self.admin_api_key.get_secret_value() in self.agent_keys():
            raise ValueError("ADMIN_API_KEY must differ from every AGENT_API_KEYS key")
        return self

    @model_validator(mode="after")
    def _audit_key_is_separate(self) -> GatewaySettings:
        # Утечка любого другого секрета не должна позволять переписать журнал.
        others = {
            self.token_secret.get_secret_value(),
            self.admin_api_key.get_secret_value(),
            self.gateway_signing_secret.get_secret_value(),
            *self.agent_keys(),
        }
        if self.audit_secret.get_secret_value() in others:
            raise ValueError("AUDIT_SECRET must differ from every other secret")
        return self

    @model_validator(mode="after")
    def _stuck_after_outlives_calls(self) -> GatewaySettings:
        # Нижняя граница без учёта ожидания занятой БД: порог ниже неё переводит ещё идущий
        # execute в unknown, а идущий откат — в rollback_failed.
        minimum = LONGEST_CALL_CHAIN * self.connector_timeout_seconds + sum(FINISH_DELAYS)
        if self.reconcile_stuck_after_seconds <= minimum:
            raise ValueError(
                f"RECONCILE_STUCK_AFTER_SECONDS must exceed {minimum:g} "
                f"({LONGEST_CALL_CHAIN} x CONNECTOR_TIMEOUT_SECONDS plus write retry pauses)"
            )
        return self

    @model_validator(mode="after")
    def _strong_secrets_outside_demo(self) -> GatewaySettings:
        if self.demo_mode:
            return self
        secrets = {
            "TOKEN_SECRET": self.token_secret.get_secret_value(),
            "ADMIN_API_KEY": self.admin_api_key.get_secret_value(),
        }
        if signing := self.gateway_signing_secret.get_secret_value():
            secrets["GATEWAY_SIGNING_SECRET"] = signing
        weak = [name for name, value in secrets.items() if len(value) < MIN_SECRET]
        if any(len(key) < MIN_SECRET for key in self.agent_keys()):
            weak.append("AGENT_API_KEYS")
        if weak:
            raise ValueError(
                f"DEMO_MODE=false needs secrets of at least {MIN_SECRET} characters: "
                + ", ".join(weak)
            )
        return self

    def agent_keys(self) -> dict[str, str]:
        return parse_agent_keys(self.agent_api_keys.get_secret_value())

    def admin_chat_ids(self) -> frozenset[int]:
        return parse_chat_ids(self.telegram_admin_chat_ids)
