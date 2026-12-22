from __future__ import annotations

from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.dto import ActionInfo, AgentContext
from aff.gateway.domain.ports.connector import ConnectorRegistry
from aff.gateway.domain.ports.params_validator import ParamsValidator
from aff.gateway.domain.ports.uow import UnitOfWorkFactory
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonObject

TOOL_SEPARATOR = "__"


def tool_name(action: ActionName) -> str:
    """Имена tools в OpenAI — только [a-zA-Z0-9_-]: `bank.transfer` -> `bank__transfer`."""
    return f"{action.connector}{TOOL_SEPARATOR}{action.action}"


ACTIONS_ENDPOINT = "actions"
TOOLS_ENDPOINT = "tools"


class ActionCatalog:
    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        validator: ParamsValidator,
        audit: AuditWriter,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._validator = validator
        self._audit = audit

    def actions(self) -> tuple[ActionInfo, ...]:
        return tuple(
            ActionInfo(spec, self._validator.json_schema(spec))
            for connector in self._registry.all()
            for spec in connector.actions()
        )

    async def list_actions(self, ctx: AgentContext) -> tuple[ActionInfo, ...]:
        await self._record(ctx, ACTIONS_ENDPOINT)
        return self.actions()

    async def list_tools(self, ctx: AgentContext) -> tuple[JsonObject, ...]:
        await self._record(ctx, TOOLS_ENDPOINT)
        return tuple(
            {
                "type": "function",
                "function": {
                    "name": tool_name(info.spec.name),
                    "description": info.spec.description or str(info.spec.name),
                    "parameters": info.schema,
                },
            }
            for info in self.actions()
        )

    async def _record(self, ctx: AgentContext, endpoint: str) -> None:
        async with self._uow() as uow:
            await self._audit.agent_request(uow, ctx, endpoint, "ok")
            await uow.commit()
