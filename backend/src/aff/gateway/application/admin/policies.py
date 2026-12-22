from __future__ import annotations

from dataclasses import dataclass

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.policy.lint import schema_warnings
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.jsontypes import JsonObject
from aff.shared.logging import get_logger

_log = get_logger(__name__)
MAX_ERROR = 1000


@dataclass(frozen=True, slots=True)
class ActivePolicy:
    policy: Policy
    raw: str
    warnings: tuple[str, ...] = ()


class PolicyAdmin:
    def __init__(
        self,
        *,
        holder: PolicyHolder,
        registry: ConnectorRegistry,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
    ) -> None:
        self._holder = holder
        self._registry = registry
        self._uow = uow
        self._audit = audit

    def current(self) -> ActivePolicy:
        policy = self._holder.current
        return ActivePolicy(policy, self._holder.raw, self._warnings(policy))

    async def reload(self, *, by: str, request_id: str | None = None) -> ActivePolicy:
        """Невалидный файл оставляет активную политику в силе (fail safe, а не fail open)."""
        try:
            policy = self._holder.reload()
        except ValueError as exc:
            error = str(exc)[:MAX_ERROR]
            await self._record(by, {"ok": False, "error": error}, request_id)
            raise InvalidParamsError(
                "Policy is invalid; the previous policy stays active", {"error": error}
            ) from exc
        warnings = self._warnings(policy)
        for warning in warnings:
            _log.warning("policy_schema_warning", warning=warning)
        await self._record(
            by, {"ok": True, "rules": len(policy.rules), "warnings": list(warnings)}, request_id
        )
        return ActivePolicy(policy, self._holder.raw, warnings)

    def _warnings(self, policy: Policy) -> tuple[str, ...]:
        specs = [spec for c in self._registry.all() for spec in c.actions()]
        return schema_warnings(policy, specs)

    async def _record(self, by: str, data: JsonObject, request_id: str | None) -> None:
        async with self._uow() as uow:
            await self._audit.write(
                uow, AuditEventType.POLICY_RELOADED, actor=by, data=data, request_id=request_id
            )
            await uow.commit()
