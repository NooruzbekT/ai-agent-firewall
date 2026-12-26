from __future__ import annotations

import sys

import anyio
from mcp.server.stdio import stdio_server
from pydantic import ValidationError

from aff.mcp.server import create_server
from aff.mcp.settings import McpSettings


async def serve(settings: McpSettings) -> None:
    server = create_server(settings)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    try:
        settings = McpSettings()  # type: ignore[call-arg]
    except ValidationError as exc:
        sys.exit(f"AGENT_API_KEY, GATEWAY_BASE_URL or GATEWAY_TIMEOUT_SECONDS: {exc}")
    anyio.run(serve, settings)


if __name__ == "__main__":
    main()
