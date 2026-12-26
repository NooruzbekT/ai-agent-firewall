from __future__ import annotations

from typing import Final

from mcp_types import Tool, ToolAnnotations

from aff.agent.domain.tools import STATUS_TOOL, TOOLS, ToolName

_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)
_CHANGES_SYSTEM = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
ANNOTATIONS: Final[dict[ToolName, ToolAnnotations]] = {
    ToolName.LIST_ACTIONS: ToolAnnotations(read_only_hint=True, open_world_hint=False),
    ToolName.READ: _READ_ONLY,
    # Предпросмотр цель не меняет, но создаёт заявку и может позвать человека.
    ToolName.PREVIEW: ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
    ),
    ToolName.STATUS: _READ_ONLY,
    ToolName.EXECUTE: _CHANGES_SYSTEM,
    ToolName.CANCEL: ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    ),
    ToolName.ROLLBACK: _CHANGES_SYSTEM,
}
_SPECS = {spec.name: spec for spec in (*TOOLS, STATUS_TOOL)}
MCP_TOOLS: Final = tuple(
    Tool(
        name=str(name),
        description=_SPECS[name].description,
        input_schema=dict(_SPECS[name].parameters),
        annotations=annotations,
    )
    for name, annotations in ANNOTATIONS.items()
)
