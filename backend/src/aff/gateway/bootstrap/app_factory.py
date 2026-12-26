from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI

from aff.gateway.bootstrap.container import Container, Overrides
from aff.gateway.bootstrap.settings import GatewaySettings
from aff.gateway.presentation.http.errors import install_error_handlers
from aff.gateway.presentation.http.metrics import RequestDurationMiddleware, RequestDurations
from aff.gateway.presentation.http.middleware import BodyLimitMiddleware, RequestIdMiddleware
from aff.gateway.presentation.http.routers import admin, agent_v1, health

MAX_BODY_BYTES = 256 * 1024
TITLE = "AI Agent Firewall"


def create_app(
    settings: GatewaySettings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    overrides: Overrides | None = None,
) -> FastAPI:
    """Контейнер собирается сразу: битый манифест или политика падают на старте."""
    container = Container(
        settings or GatewaySettings(),  # type: ignore[call-arg]
        os.environ if env is None else env,
        overrides or Overrides(),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await container.startup()
        try:
            yield
        finally:
            await container.aclose()

    docs = container.settings.demo_mode
    app = FastAPI(
        title=TITLE,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.container = container
    install_error_handlers(app)
    app.state.request_durations = RequestDurations()
    app.add_middleware(BodyLimitMiddleware, max_body_size=MAX_BODY_BYTES)
    app.add_middleware(RequestDurationMiddleware, durations=app.state.request_durations)
    app.add_middleware(RequestIdMiddleware)
    mount_routes(app)
    return app


def mount_routes(app: FastAPI) -> None:
    """Общая точка для приложения и выгрузки OpenAPI (scripts/openapi.py)."""
    app.include_router(health.router)
    app.include_router(agent_v1.router)
    app.include_router(admin.router)
