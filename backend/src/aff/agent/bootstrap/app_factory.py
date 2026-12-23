from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from aff.agent.bootstrap.container import Container, Overrides
from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.presentation.http.errors import install_error_handlers
from aff.agent.presentation.http.routers import runs

MAX_BODY_BYTES = 64 * 1024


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

    app = FastAPI(title="AI Agent Firewall: agent", lifespan=lifespan, max_body_size=MAX_BODY_BYTES)
    app.state.container = container
    install_error_handlers(app)
    app.include_router(runs.router)
    app.include_router(runs.health_router)
    return app
