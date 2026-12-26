from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from aff.agent.domain.limits import MAX_WAIT_SECONDS
from aff.shared.jsontypes import JsonObject


class ToolName(StrEnum):
    LIST_ACTIONS = "list_actions"
    READ = "read"
    PREVIEW = "preview_operation"
    WAIT_FOR_APPROVAL = "wait_for_approval"
    STATUS = "get_intent"
    EXECUTE = "execute_operation"
    CANCEL = "cancel_intent"
    ROLLBACK = "rollback_operation"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: ToolName
    description: str
    parameters: JsonObject

    def as_openai(self) -> JsonObject:
        return {
            "type": "function",
            "function": {
                "name": str(self.name),
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _object(properties: JsonObject, required: list[str]) -> JsonObject:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


_ID: JsonObject = {"type": "string", "minLength": 1, "maxLength": 64}

# Токена нет ни в одном инструменте: его подставляет рантайм по intent_id.
TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        ToolName.LIST_ACTIONS,
        "List actions available through the firewall with their parameter schemas.",
        _object({}, []),
    ),
    ToolSpec(
        ToolName.READ,
        "Read a collection from a connected system, e.g. connector=crm resource=customers "
        "or connector=bank resource=accounts. Hidden values are shown as [hidden].",
        _object({"connector": _ID, "resource": _ID}, ["connector", "resource"]),
    ),
    ToolSpec(
        ToolName.PREVIEW,
        "Ask the firewall to evaluate an action before running it. Always call this first. "
        "Returns the decision (approved, pending_approval or denied), simulated effects and risk.",
        _object(
            {
                "action": {"type": "string", "description": "connector.action, e.g. bank.transfer"},
                "params": {"type": "object"},
                "reason": {"type": "string", "maxLength": 500},
            },
            ["action", "params"],
        ),
    ),
    ToolSpec(
        ToolName.WAIT_FOR_APPROVAL,
        "Wait until a human approves or rejects a pending intent.",
        _object(
            {
                "intent_id": _ID,
                "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_WAIT_SECONDS},
            },
            ["intent_id"],
        ),
    ),
    ToolSpec(
        ToolName.EXECUTE,
        "Execute an approved intent with exactly the parameters that were previewed.",
        _object(
            {"intent_id": _ID, "action": {"type": "string"}, "params": {"type": "object"}},
            ["intent_id", "action", "params"],
        ),
    ),
    ToolSpec(
        ToolName.CANCEL,
        "Withdraw your own intent that is pending approval or approved but not executed "
        "when it is no longer needed. Its token stops working. Say why in reason.",
        _object({"intent_id": _ID, "reason": {"type": "string", "maxLength": 500}}, ["intent_id"]),
    ),
    ToolSpec(
        ToolName.ROLLBACK,
        "Roll back an executed operation.",
        _object({"operation_id": _ID}, ["operation_id"]),
    ),
)
# Для клиентов MCP вместо wait_for_approval: их вызов инструмента ограничен по времени.
STATUS_TOOL = ToolSpec(
    ToolName.STATUS,
    "Get the current state of your own intent. Returns at once: while the status is "
    "pending_approval a human has not decided yet, so tell the user and check again later "
    "instead of calling this in a loop.",
    _object({"intent_id": _ID}, ["intent_id"]),
)
