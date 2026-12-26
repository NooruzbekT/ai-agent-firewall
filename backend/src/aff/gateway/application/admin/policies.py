from __future__ import annotations

from dataclasses import dataclass

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import InvalidParamsError
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.ports.repositories import AuditFilter
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.shared.jsontypes import JsonObject, JsonValue
from aff.shared.logging import get_logger

_log = get_logger(__name__)
MAX_ERROR = 1000


@dataclass(frozen=True, slots=True)
class ActivePolicy:
    policy: Policy
    raw: str
    sha256: str
    warnings: tuple[str, ...] = ()


class PolicyAdmin:
    def __init__(
        self,
        *,
        holder: PolicyHolder,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
    ) -> None:
        self._holder = holder
        self._uow = uow
        self._audit = audit

    def current(self) -> ActivePolicy:
        return self._view()

    async def record_startup(self) -> None:
        """Файл могли сменить, пока шлюз стоял: сравнивается с последней записью журнала."""
        active = self._holder.active
        async with self._uow() as uow:
            page = await uow.audit.list(
                AuditFilter(events=(AuditEventType.POLICY_RELOADED,)), None, 1
            )
            previous = page.items[0].event.data.get("sha256") if page.items else None
            if previous == active.sha256:
                return
            data = {"reason": "startup", **self._loaded_data(self._view(), previous)}
            await self._write(uow, GATEWAY_ACTOR, data, None)
            await uow.commit()

    async def reload(self, *, by: str, request_id: str | None = None) -> ActivePolicy:
        """Невалидный файл оставляет активную политику в силе."""
        previous = self._holder.active.sha256
        try:
            self._holder.reload()
        except ValueError as exc:
            error = str(exc)[:MAX_ERROR]
            await self._record(by, {"ok": False, "error": error, "sha256": previous}, request_id)
            raise InvalidParamsError(
                "Policy is invalid; the previous policy stays active", {"error": error}
            ) from exc
        view = self._view()
        for warning in view.warnings:
            _log.warning("policy_schema_warning", warning=warning)
        await self._record(by, self._loaded_data(view, previous), request_id)
        return view

    def _view(self) -> ActivePolicy:
        active = self._holder.active
        return ActivePolicy(active.policy, active.raw, active.sha256, self._holder.warnings())

    @staticmethod
    def _loaded_data(view: ActivePolicy, previous: JsonValue) -> JsonObject:
        """`sha256` в каждой записи — политика, активная после события."""
        return {
            "ok": True,
            "sha256": view.sha256,
            "previous_sha256": previous,
            "rules": len(view.policy.rules),
            "warnings": list(view.warnings),
        }

    async def _record(self, by: str, data: JsonObject, request_id: str | None) -> None:
        async with self._uow() as uow:
            await self._write(uow, by, data, request_id)
            await uow.commit()

    async def _write(
        self, uow: UnitOfWork, by: str, data: JsonObject, request_id: str | None
    ) -> None:
        await self._audit.write(
            uow, AuditEventType.POLICY_RELOADED, actor=by, data=data, request_id=request_id
        )
