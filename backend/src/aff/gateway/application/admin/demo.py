from __future__ import annotations

import asyncio
from dataclasses import dataclass

from aff.gateway.application.admin.probe import probe
from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.policies import mark_pending_reset, mark_spending_reset
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import (
    ConnectorNotFoundError,
    DemoModeDisabledError,
    DomainError,
    InvalidStateError,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry, DemoControls
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.shared.jsontypes import JsonObject, JsonValue


@dataclass(frozen=True, slots=True)
class ResetOutcome:
    connector: str
    ok: bool
    error: str | None = None


class DemoControl:
    """Сброс стирает данные только в моках: журнал и заявки шлюза остаются, а лимиты считаются
    заново от отметки сброса."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        audit: AuditWriter,
        registry: ConnectorRegistry,
        demo_mode: bool,
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._registry = registry
        self._demo_mode = demo_mode

    async def set_chaos(
        self, connector: str, mode: str, *, by: str, request_id: str | None = None
    ) -> None:
        self._require_demo()
        target = self._registry.get(connector)
        if target is None:
            raise ConnectorNotFoundError(details={"connector": connector})
        if not isinstance(target, DemoControls):
            raise InvalidStateError("Connector has no demo controls", {"connector": connector})
        data: dict[str, JsonValue] = {"connector": connector, "mode": mode}
        try:
            await target.set_chaos(mode)
        except Exception as exc:
            error = str(exc.code) if isinstance(exc, DomainError) else f"error:{type(exc).__name__}"
            await self._record(
                AuditEventType.CHAOS_CHANGED,
                by,
                {**data, "ok": False, "error": error},
                request_id,
            )
            raise
        await self._record(AuditEventType.CHAOS_CHANGED, by, {**data, "ok": True}, request_id)

    async def reset(self, *, by: str, request_id: str | None = None) -> tuple[ResetOutcome, ...]:
        self._require_demo()
        targets = [c for c in self._registry.all() if isinstance(c, DemoControls)]
        results = await asyncio.gather(
            *(probe(t.reset(), "reset", connector=t.name) for t in targets)
        )
        outcomes = tuple(
            ResetOutcome(t.name, error is None, error)
            for t, (_, error) in zip(targets, results, strict=True)
        )
        data: JsonObject = {
            "results": [{"connector": o.connector, "error": o.error} for o in outcomes],
            "limits_reset": [o.connector for o in outcomes if o.ok],
        }
        async with self._uow() as uow:
            record = await self._audit.write(
                uow, AuditEventType.DEMO_RESET, actor=by, data=data, request_id=request_id
            )
            if any(o.ok for o in outcomes):
                await mark_pending_reset(uow, record.event.ts)
            for outcome in outcomes:
                if outcome.ok:
                    await mark_spending_reset(uow, outcome.connector, record.event.ts)
            await uow.commit()
        return outcomes

    def _require_demo(self) -> None:
        if not self._demo_mode:
            raise DemoModeDisabledError()

    async def _record(
        self, event: AuditEventType, by: str, data: JsonObject, request_id: str | None
    ) -> None:
        async with self._uow() as uow:
            await self._audit.write(uow, event, actor=by, data=data, request_id=request_id)
            await uow.commit()
