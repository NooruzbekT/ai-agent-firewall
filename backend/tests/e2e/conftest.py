from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from aff.agent.application.run_service import RunService
from aff.agent.bootstrap.app_factory import create_app
from aff.agent.bootstrap.container import Container, Overrides
from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.domain.ports import LlmPort
from tests.integration.conftest import (  # noqa: F401 - фикстуры шлюза
    AGENT_KEY,
    Gateway,
    GatewayFactory,
    gateway,
    make_gateway,
)

OPERATOR_KEY = "operator-key"
PROBE_TARGETS = "http://bank-mock/accounts,http://crm-mock/customers,http://127.0.0.1:9001/accounts"


class Recorder(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self.inner = inner
        self.bodies: list[bytes] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self.inner.handle_async_request(request)
        body = await response.aread()
        self.bodies.append(body)
        return httpx2.Response(response.status_code, headers=response.headers, content=body)


class Hosts(httpx2.AsyncBaseTransport):
    def __init__(self, routes: dict[str, httpx2.AsyncBaseTransport]) -> None:
        self.routes = routes

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        transport = self.routes.get(request.url.host)
        if transport is None:
            raise httpx2.ConnectError("network unreachable", request=request)
        return await transport.handle_async_request(request)


@dataclass(slots=True)
class Stack:
    gateway: Gateway
    app: FastAPI
    client: httpx2.AsyncClient
    recorder: Recorder

    @property
    def runs(self) -> RunService:
        container: Container = self.app.state.container
        return container.runs

    async def start(self, **body: Any) -> str:
        response = await self.client.post("/runs", json=body)
        assert response.status_code == 202, response.text
        run_id: str = response.json()["id"]
        return run_id

    async def finished(self, run_id: str) -> dict[str, Any]:
        await self.runs.wait(run_id)
        response = await self.client.get(f"/runs/{run_id}")
        assert response.status_code == 200
        run: dict[str, Any] = response.json()
        return run

    async def scenario(self, name: str) -> dict[str, Any]:
        return await self.finished(await self.start(mode="scenario", name=name))


type StackFactory = Callable[..., Awaitable[Stack]]


def checks(run: dict[str, Any]) -> list[tuple[str, bool]]:
    return [(s["text"], s["ok"]) for s in run["steps"] if s["kind"] == "check"]


@pytest.fixture
async def make_stack(make_gateway: GatewayFactory) -> AsyncIterator[StackFactory]:  # noqa: F811
    async with AsyncExitStack() as stack:

        async def make(llm: LlmPort | None = None, **settings: Any) -> Stack:
            gw = await make_gateway()
            recorder = Recorder(httpx2.ASGITransport(app=gw.app))
            probe = Hosts({"bank-mock": gw.bank.transport(), "crm-mock": gw.crm.transport()})
            agent_settings = AgentSettings(
                **{
                    "gateway_base_url": "http://gateway",
                    "agent_api_key": SecretStr(AGENT_KEY),
                    "agent_operator_key": SecretStr(OPERATOR_KEY),
                    "approval_poll_seconds": 0.01,
                    "approval_wait_seconds": 5,
                    "bypass_targets": PROBE_TARGETS,
                    **settings,
                }
            )
            overrides = Overrides(gateway_transport=recorder, probe_transport=probe, llm=llm)
            app = create_app(agent_settings, overrides)
            await stack.enter_async_context(app.router.lifespan_context(app))
            client = await stack.enter_async_context(
                httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app),
                    base_url="http://agent",
                    headers={"X-Operator-Key": OPERATOR_KEY},
                )
            )
            return Stack(gw, app, client, recorder)

        yield make


@pytest.fixture
async def stack(make_stack: StackFactory) -> Stack:
    return await make_stack()
