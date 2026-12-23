from __future__ import annotations

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import AgentContext
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.taint import SessionTaint
from aff.gateway.domain.errors import (
    ConnectorNotFoundError,
    DomainError,
    ReadDeniedError,
    ResourceNotFoundError,
)
from aff.gateway.domain.ports.connector import ConnectorRegistry, ResourceInfo, ResourceReader
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.services.redaction import redact_object
from aff.shared.jsontypes import JsonObject, JsonValue

ENDPOINT = "read"


class ReadResource:
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        policies: PolicyHolder,
        audit: AuditWriter,
        taint: SessionTaint,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._policies = policies
        self._audit = audit
        self._taint = taint

    async def __call__(self, ctx: AgentContext, connector: str, resource: str) -> JsonObject:
        request: dict[str, JsonValue] = {"connector": connector, "resource": resource}
        try:
            # До поиска: без разрешения агент не узнаёт, какие ресурсы есть.
            if not self._policies.current.allows_read(connector, resource, ctx.agent_id):
                raise ReadDeniedError(details=dict(request))
            reader, info = self._find(connector, resource)
            data = await reader.read_resource(resource)
        except DomainError as exc:
            await self._record(ctx, str(exc.code), request)
            raise
        sources = info.taint_sources(connector)
        if sources:
            request["untrusted"] = list(sources)
        await self._record(ctx, "ok", request, sources)
        return redact_object(data, info.agent_fields)

    def _find(self, connector: str, resource: str) -> tuple[ResourceReader, ResourceInfo]:
        found = self._registry.get(connector)
        if found is None:
            raise ConnectorNotFoundError(details={"connector": connector})
        if isinstance(found, ResourceReader):
            for info in found.resources():
                if info.name == resource:
                    return found, info
        raise ResourceNotFoundError(details={"connector": connector, "resource": resource})

    async def _record(
        self, ctx: AgentContext, outcome: str, data: JsonObject, sources: tuple[str, ...] = ()
    ) -> None:
        async with self._uow() as uow:
            await self._audit.agent_request(uow, ctx, ENDPOINT, outcome, data=data)
            await self._taint.mark(uow, ctx, sources)
            await uow.commit()
