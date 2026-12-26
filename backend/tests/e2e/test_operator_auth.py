from __future__ import annotations

import pytest
from fastapi.routing import APIRoute
from pydantic import SecretStr, ValidationError

from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.presentation.http.routers import runs
from tests.e2e.conftest import Stack


def _routes() -> list[tuple[str, str]]:
    return [
        (method, route.path.replace("{run_id}", "run_1"))
        for route in runs.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    ]


@pytest.mark.parametrize("key", [None, "wrong-key", ""])
async def test_every_agent_route_needs_operator_key(stack: Stack, key: str | None) -> None:
    if key is None:
        stack.client.headers.pop("X-Operator-Key")
    else:
        stack.client.headers["X-Operator-Key"] = key
    routes = _routes()

    assert len(routes) == 6
    for method, path in routes:
        response = await stack.client.request(method, path, json={"mode": "bogus"})
        assert response.status_code == 401, (method, path)
        assert response.json()["error"]["code"] == "unauthorized"
    assert stack.runs.recent(10) == []
    assert await stack.gateway.events() == []


async def test_openapi_names_run_enums(stack: Stack) -> None:
    schemas = (await stack.client.get("/openapi.json")).json()["components"]["schemas"]

    for name in ("RunMode", "RunStatus", "StepKind", "ProbeOutcome", "GatewayOutcomeView"):
        assert name in schemas, name


async def test_health_is_open(stack: Stack) -> None:
    stack.client.headers.pop("X-Operator-Key")

    response = await stack.client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "llm": False}


def test_operator_key_must_differ_from_agent_key() -> None:
    with pytest.raises(ValidationError, match="must differ"):
        AgentSettings(agent_api_key=SecretStr("same"), agent_operator_key=SecretStr("same"))
