from __future__ import annotations

from collections.abc import Mapping

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import AgentContext
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.crypto import constant_time_equals, sha256_hex
from aff.shared.jsontypes import JsonObject, JsonValue

UNKNOWN_ACTOR = "unknown"
MAX_AUDIT_PATH = 256


class AgentAuthenticator:
    def __init__(self, keys: Mapping[str, str]) -> None:
        """`keys`: API-ключ -> agent_id."""
        if any(not key for key in keys):
            raise ValueError("agent API keys must not be empty")
        self._digests = tuple((sha256_hex(key), agent_id) for key, agent_id in keys.items())

    def authenticate(self, presented: str | None) -> str | None:
        if not presented:
            return None
        # Дайджесты фиксированной длины и без раннего выхода: по времени не узнать ни длину
        # ключа, ни какой ключ совпал.
        digest = sha256_hex(presented)
        agent: str | None = None
        for expected, agent_id in self._digests:
            if constant_time_equals(digest, expected):
                agent = agent_id
        return agent


class AdminAuthenticator:
    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("admin API key must not be empty")
        self._digest = sha256_hex(key)

    def authenticate(self, presented: str | None) -> bool:
        return bool(presented) and constant_time_equals(sha256_hex(presented or ""), self._digest)


class RecordAuthFailure:
    def __init__(self, uow: UnitOfWorkFactory, audit: AuditWriter) -> None:
        self._uow = uow
        self._audit = audit

    async def __call__(
        self,
        *,
        method: str,
        path: str,
        reason: str,
        request_id: str | None = None,
        subject: str | None = None,
    ) -> None:
        """`subject` — опознанный, но не допущенный вызывающий (например, пользователь Telegram)."""
        data: dict[str, JsonValue] = {
            "method": method,
            "path": path[:MAX_AUDIT_PATH],
            "reason": reason,
        }
        if subject is not None:
            data["subject"] = subject
        async with self._uow() as uow:
            await self._audit.write(
                uow,
                AuditEventType.AUTH_FAILED,
                actor=UNKNOWN_ACTOR,
                data=data,
                request_id=request_id,
            )
            await uow.commit()


class RecordAgentRequest:
    """`agent_request` для вызовов, отклонённых до запуска use case (схема, неизвестный маршрут)."""

    def __init__(self, uow: UnitOfWorkFactory, audit: AuditWriter) -> None:
        self._uow = uow
        self._audit = audit

    async def __call__(
        self, ctx: AgentContext, *, endpoint: str, outcome: str, data: JsonObject
    ) -> None:
        async with self._uow() as uow:
            await self._audit.agent_request(uow, ctx, endpoint, outcome, data=data)
            await uow.commit()
