from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, JsonValue

from aff.gateway.application.dto import ActionInfo
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.shared.api import ApiModel


class ActionView(ApiModel):
    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)
    name: str
    connector: str
    description: str
    params_schema: dict[str, JsonValue] = Field(alias="schema")
    simulation: Simulation
    reversibility: Reversibility

    @classmethod
    def of(cls, info: ActionInfo) -> ActionView:
        spec = info.spec
        return cls.model_validate(
            {
                "name": str(spec.name),
                "connector": spec.connector,
                "description": spec.description,
                "schema": jsonable(info.schema),
                "simulation": str(spec.simulation),
                "reversibility": str(spec.reversibility),
            }
        )


class ActionsResponse(ApiModel):
    items: list[ActionView]


class ToolFunctionView(ApiModel):
    name: str
    description: str
    parameters: dict[str, JsonValue]


class ToolView(ApiModel):
    type: Literal["function"] = "function"
    function: ToolFunctionView


class ToolsResponse(ApiModel):
    tools: list[ToolView]


class ResourceResponse(ApiModel):
    """Значения вне `agent_fields` ресурса — "[hidden]"."""

    connector: str
    resource: str
    data: dict[str, JsonValue]
