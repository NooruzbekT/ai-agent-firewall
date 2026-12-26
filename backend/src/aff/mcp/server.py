from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version

import anyio
import httpx2
from mcp import MCPError
from mcp.server import Server, ServerRequestContext
from mcp_types import (
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)

from aff.agent.application.tool_runtime import ToolRuntime
from aff.agent.domain.limits import WITHDRAW_TIMEOUT_SECONDS
from aff.agent.domain.tools import ToolName
from aff.agent.infrastructure.gateway_client import HttpGatewayClient
from aff.agent.infrastructure.memory_token_vault import MemoryTokenVault
from aff.mcp.results import tool_result
from aff.mcp.settings import McpSettings
from aff.mcp.tools import ANNOTATIONS, MCP_TOOLS
from aff.shared.ids import IdPrefix, new_id

NAME = "ai-agent-firewall"
INSTRUCTIONS = """Bank and CRM behind a security firewall.
- Before any change call preview_operation, then execute_operation with the same action and params.
- pending_approval: a human outside this chat decides. Give the user the binding_code, check
  get_intent later; the user of this chat cannot approve it.
- denied, rejected or expired: report it, do not retry or split the action.
- Withdraw an intent you will not execute with cancel_intent."""
WITHDRAW_REASON = "Клиент MCP отключился, заявка больше не нужна"


def create_server(
    settings: McpSettings, transport: httpx2.AsyncBaseTransport | None = None
) -> Server[ToolRuntime]:
    @asynccontextmanager
    async def connection(_: Server[ToolRuntime]) -> AsyncIterator[ToolRuntime]:
        """Соединение — один сеанс шлюза: по нему идут метка taint и владение заявками."""
        client = HttpGatewayClient(
            settings.gateway_base_url,
            settings.agent_api_key.get_secret_value(),
            timeout=settings.gateway_timeout_seconds,
            transport=transport,
        )
        runtime = ToolRuntime(
            gateway=client.for_session(new_id(IdPrefix.MCP)), vault=MemoryTokenVault()
        )
        try:
            yield runtime
        finally:
            # Токены уходят вместе с процессом: одобренную позже заявку никто не исполнит.
            with anyio.move_on_after(WITHDRAW_TIMEOUT_SECONDS, shield=True):
                await runtime.withdraw_open(WITHDRAW_REASON)
            with anyio.CancelScope(shield=True):
                await client.aclose()

    return Server(
        NAME,
        version=version("aff"),
        instructions=INSTRUCTIONS,
        lifespan=connection,
        on_list_tools=_list_tools,
        on_call_tool=_call_tool,
    )


async def _list_tools(
    _: ServerRequestContext[ToolRuntime], __: PaginatedRequestParams | None
) -> ListToolsResult:
    return ListToolsResult(tools=list(MCP_TOOLS))


async def _call_tool(
    ctx: ServerRequestContext[ToolRuntime], params: CallToolRequestParams
) -> CallToolResult:
    if params.name not in ANNOTATIONS:
        raise MCPError(INVALID_PARAMS, f"Unknown tool: {params.name[:64]}")
    # Отменённый клиентом вызов доводится до ответа: иначе созданная заявка осталась бы без учёта.
    with anyio.CancelScope(shield=True):
        outcome = await ctx.lifespan_context.call(params.name, params.arguments or {})
    return tool_result(ToolName(params.name), outcome)
