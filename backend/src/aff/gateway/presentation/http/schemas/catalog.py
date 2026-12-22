from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from aff.gateway.application.dto import ActionInfo
from aff.gateway.presentation.http.schemas.convert import jsonable


class ActionView(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True, validate_by_name=True)
    name: str
    connector: str
    description: str
    params_schema: dict[str, JsonValue] = Field(alias="schema")
    simulation: Literal["native", "snapshot", "none"]
    reversibility: Literal["compensatable", "irreversible"]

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


class ActionsResponse(BaseModel):
    items: list[ActionView]


class ToolFunctionView(BaseModel):
    name: str
    description: str
    parameters: dict[str, JsonValue]


class ToolView(BaseModel):
    type: Literal["function"] = "function"
    function: ToolFunctionView


class ToolsResponse(BaseModel):
    tools: list[ToolView]
