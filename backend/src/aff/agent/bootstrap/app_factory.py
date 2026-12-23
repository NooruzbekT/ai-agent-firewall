from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from aff.agent.bootstrap.container import Container, Overrides
from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.presentation.http.errors import install_error_handlers
from aff.agent.presentation.http.routers import runs

MAX_BODY_BYTES = 64 * 1024
TITLE = "AI Agent Firewall: agent"


def create_app(
    settings: AgentSettings | None = None, overrides: Overrides | None = None
) -> FastAPI:
    container = Container(settings or AgentSettings(), overrides)  # type: ignore[call-arg]

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await container.aclose()

    app = FastAPI(title=TITLE, lifespan=lifespan, max_body_size=MAX_BODY_BYTES)
    app.state.container = container
    install_error_handlers(app)
    mount_routes(app)
    return app


def mount_routes(app: FastAPI) -> None:
    """Общая точка для приложения и выгрузки OpenAPI (scripts/openapi.py)."""
    app.include_router(runs.router)
    app.include_router(runs.health_router)
