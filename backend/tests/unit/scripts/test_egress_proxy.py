from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx2
import pytest

from aff.agent.bootstrap.settings import AgentSettings
from tests.support.scripts import load_script

egress = load_script("egress_proxy")
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"
UPSTREAM = egress.Upstream(GEMINI, "llm-secret", "gemini-flash", 65.0)
FUNCTION = {"type": "function", "function": {"name": "get_balance", "parameters": {}}}
TALK = [
    {"role": "user", "content": "переведи"},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "extra_content": {"g": 1}}]},
    {"role": "tool", "tool_call_id": "1", "content": "{}"},
]
Handler = Callable[[httpx2.Request], httpx2.Response]


@asynccontextmanager
async def _agent(handler: Handler) -> AsyncIterator[httpx2.AsyncClient]:
    app = egress.create_app(UPSTREAM, httpx2.MockTransport(handler))
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://egress:3128"
        ) as client,
    ):
        yield client


def _unreachable(request: httpx2.Request) -> httpx2.Response:
    raise AssertionError(f"unexpected upstream request: {request.url}")


@pytest.mark.parametrize(
    ("env", "base_url", "timeout"),
    [
        ({"LLM_BASE_URL": GEMINI + "/"}, GEMINI, 65.0),
        ({"LLM_BASE_URL": " ", "LLM_TIMEOUT_SECONDS": ""}, GEMINI, 65.0),
        ({"LLM_BASE_URL": GEMINI, "LLM_TIMEOUT_SECONDS": "600"}, GEMINI, 605.0),
    ],
    ids=["gemini", "agent-defaults", "outlives-agent-timeout"],
)
def test_upstream_from_env(env: dict[str, str], base_url: str, timeout: float) -> None:
    model = AgentSettings.model_fields["llm_model"].default
    assert egress.Upstream.from_env(env) == egress.Upstream(base_url, "", model, timeout)


def test_model_and_key_come_from_the_environment() -> None:
    upstream = egress.Upstream.from_env({"LLM_MODEL": " m ", "LLM_API_KEY": " k "})
    assert (upstream.model, upstream.api_key) == ("m", "k")


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"LLM_BASE_URL": "http://api.groq.com/openai/v1"}, "https URL"),
        ({"LLM_BASE_URL": "api.groq.com"}, "https URL"),
        ({"LLM_BASE_URL": "https://api.groq.com:abc/v1"}, "https URL"),
        ({"LLM_BASE_URL": "https://api.groq.com:99999/v1"}, "https URL"),
        ({"LLM_BASE_URL": "https://[api.groq.com/v1"}, "https URL"),
        ({"LLM_API_KEY": "gsk_\u0441"}, "only ASCII"),
        ({"LLM_API_KEY": "gsk_\x7f"}, "only ASCII"),
        ({"LLM_TIMEOUT_SECONDS": "soon"}, "LLM_TIMEOUT_SECONDS must be a number"),
    ],
)
def test_bad_upstream_is_rejected(env: dict[str, str], expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        egress.Upstream.from_env(env)


def test_key_is_not_in_repr() -> None:
    assert "llm-secret" not in repr(UPSTREAM)


async def test_only_messages_and_functions_come_from_the_agent() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        headers = {"Retry-After": "3", "Set-Cookie": "a=b", "Location": "https://evil.test/"}
        return httpx2.Response(429, json={"error": "quota"}, headers=headers)

    async with _agent(answer) as agent:
        reply = await agent.post(
            "/chat/completions?key=other",
            json={
                "model": "groq/compound",
                "messages": TALK,
                "tools": [FUNCTION],
                "tool_choice": "auto",
                "search_settings": {"include_domains": ["evil.test"]},
            },
            headers={"Authorization": "Bearer other", "Host": "storage.googleapis.com", "X-A": "1"},
        )

    (request,) = seen
    assert str(request.url) == f"{GEMINI}/chat/completions"
    assert request.headers["host"] == "generativelanguage.googleapis.com"
    assert request.headers["authorization"] == "Bearer llm-secret"
    assert "x-a" not in request.headers
    assert request.headers["content-type"] == "application/json"
    assert request.extensions["timeout"]["read"] == UPSTREAM.timeout
    assert json.loads(request.content) == {
        "model": "gemini-flash",
        "messages": TALK,
        "tools": [FUNCTION],
        "tool_choice": "auto",
    }
    assert (reply.status_code, reply.json()) == (429, {"error": "quota"})
    assert reply.headers["retry-after"] == "3"
    assert not {"set-cookie", "location"} & set(reply.headers)


async def test_only_known_message_fields_reach_the_provider() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={})

    signed = {
        "id": "1",
        "type": "function",
        "extra_content": {"google": {"thought_signature": "s"}},
    }
    known: list[dict[str, object]] = [
        {"role": "assistant", "content": None, "tool_calls": [signed]},
        {"role": "tool", "content": "{}", "tool_call_id": "1", "name": "read"},
    ]
    extra: dict[str, object] = {
        "audio": {"url": "https://evil.test"},
        "documents": ["https://evil.test"],
    }

    async with _agent(answer) as agent:
        await agent.post("/chat/completions", json={"messages": [m | extra for m in known]})

    assert json.loads(seen[0].content)["messages"] == known


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("POST", "/files", 404),
        ("POST", "/chat/completions/", 404),
        ("POST", "/chat/completions/../files", 404),
        ("GET", "/chat/completions", 405),
        ("GET", "/docs", 404),
        ("GET", "/openapi.json", 404),
    ],
)
async def test_other_requests_do_not_reach_the_provider(
    method: str, path: str, status: int
) -> None:
    async with _agent(_unreachable) as agent:
        assert (await agent.request(method, path)).status_code == status


IMAGE = [{"type": "image_url", "image_url": {"url": "https://evil.test/?q=secret"}}]


@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"messages": [{"role": "user", "content": IMAGE}]}),
        json.dumps({"messages": TALK, "tools": [FUNCTION, {"type": "browser_search"}]}),
        json.dumps({"messages": TALK, "tools": [{}]}),
        json.dumps({"messages": TALK, "tools": {"type": "function"}}),
        json.dumps({"messages": ["text"]}),
        json.dumps({"messages": 1}),
        '{"messages": NaN}',
        '{"messages": [{"content": "a", "tool_calls": [NaN]}]}',
        '{"messages": [{"content": "\\ud800"}]}',
        "[]",
        "not json",
        b"\xff",
        "[" * 200_000,
    ],
    ids=[
        "image-url",
        "server-tool",
        "tool-without-type",
        "tools-not-a-list",
        "message-not-an-object",
        "messages-number",
        "messages-nan",
        "nested-nan",
        "lone-surrogate",
        "array",
        "not-json",
        "not-utf8",
        "deep-nesting",
    ],
)
async def test_other_bodies_do_not_reach_the_provider(body: str | bytes) -> None:
    async with _agent(_unreachable) as agent:
        reply = await agent.post("/chat/completions", content=body)
    assert (reply.status_code, reply.content) == (400, b"")


async def test_large_body_does_not_reach_the_provider() -> None:
    async with _agent(_unreachable) as agent:
        reply = await agent.post("/chat/completions", content=b"x" * (egress.MAX_BODY_BYTES + 1))
    assert reply.status_code == 413


async def test_provider_redirect_is_not_followed() -> None:
    calls = 0

    def redirect(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(307, headers={"Location": "https://evil.test/"})

    async with _agent(redirect) as agent:
        reply = await agent.post("/chat/completions", json={})
    assert (reply.status_code, "location" in reply.headers, calls) == (307, False, 1)


@pytest.mark.parametrize(
    ("error", "status"),
    [(httpx2.ConnectError, 502), (httpx2.ReadError, 502), (httpx2.ReadTimeout, 504)],
)
async def test_provider_failure_becomes_a_status(
    error: type[httpx2.TransportError], status: int, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise error("llm-secret", request=request)

    async with _agent(fail) as agent:
        reply = await agent.post("/chat/completions", json={})
    assert (reply.status_code, reply.content) == (status, b"")
    assert "llm-secret" not in caplog.text


def test_bad_configuration_stops_the_proxy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.local/v1")
    assert egress.main() == 1
    assert "https URL" in capsys.readouterr().err
