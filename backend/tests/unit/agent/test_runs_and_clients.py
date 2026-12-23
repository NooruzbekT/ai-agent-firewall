from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx2
import pytest

from aff.agent.application.run_service import RunService
from aff.agent.application.scenarios import Scenario, ScenarioContext
from aff.agent.application.tool_runtime import ToolRuntime
from aff.agent.domain.errors import LlmNotConfiguredError, TooManyRunsError
from aff.agent.domain.ports import GatewayUnavailableError, LlmError, LlmReply, ProbeResult
from aff.agent.domain.run import Run, RunMode, RunStatus
from aff.agent.infrastructure.gateway_client import HttpGatewayClient
from aff.agent.infrastructure.llm_client import OpenAiCompatibleLlm
from aff.agent.infrastructure.memory_run_repository import MemoryRunRepository
from aff.agent.infrastructure.memory_token_vault import MemoryTokenVault
from aff.shared.jsontypes import JsonObject
from tests.fakes.llm import StubLlm
from tests.unit.agent.test_tool_runtime import FakeGateway

T0 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return T0


class Ids:
    def __init__(self) -> None:
        self.n = 0

    def new_run_id(self) -> str:
        self.n += 1
        return f"run_{self.n}"


class NoProbe:
    async def probe(self) -> list[ProbeResult]:
        return []


class Blocking(Scenario):
    name = "blocking"
    description = "waits until released"

    def __init__(self) -> None:
        self.release = asyncio.Event()

    async def run(self, ctx: ScenarioContext) -> None:
        await self.release.wait()


class Broken(Scenario):
    name = "broken"
    description = "crashes"

    async def run(self, ctx: ScenarioContext) -> None:
        raise RuntimeError("secret detail")


def _service(
    *scenarios: Scenario,
    max_active: int = 4,
    llm: StubLlm | None = None,
    run_timeout: float = 60,
) -> RunService:
    return RunService(
        runs=MemoryRunRepository(),
        runtime=lambda _: ToolRuntime(gateway=FakeGateway(), vault=MemoryTokenVault()),
        llm=llm,
        probe=NoProbe(),
        clock=Clock(),
        ids=Ids(),
        max_active=max_active,
        run_timeout=run_timeout,
        scenarios=scenarios,
    )


async def test_active_runs_are_limited() -> None:
    blocking = Blocking()
    service = _service(blocking, max_active=2)
    service.start_scenario("blocking")
    service.start_scenario("blocking")

    with pytest.raises(TooManyRunsError):
        service.start_scenario("blocking")

    blocking.release.set()
    await asyncio.gather(*(service.wait(r.id) for r in service.recent(10)))
    assert service.start_scenario("blocking").is_running
    await service.aclose()


async def test_crash_marks_run_error_without_details() -> None:
    service = _service(Broken())

    run = await service.wait(service.start_scenario("broken").id)

    assert run.status is RunStatus.ERROR
    assert run.steps[-1].text == "Внутренняя ошибка агента: RuntimeError"
    assert "secret detail" not in repr(run.steps)


async def test_run_timeout_stops_hung_run() -> None:
    blocking = Blocking()
    service = _service(blocking, run_timeout=0.03)

    async with asyncio.timeout(2):
        run = await service.wait(service.start_scenario("blocking").id)

    assert run.status is RunStatus.ERROR
    assert run.steps[-1].text == "Превышено время запуска (0.03 сек)"


async def test_inner_timeout_is_not_reported_as_run_timeout() -> None:
    class InnerTimeout(Scenario):
        name = "inner_timeout"
        description = "inner TimeoutError"

        async def run(self, ctx: ScenarioContext) -> None:
            raise TimeoutError

    service = _service(InnerTimeout())

    run = await service.wait(service.start_scenario("inner_timeout").id)

    assert run.status is RunStatus.ERROR
    assert run.steps[-1].text == "Внутренняя ошибка агента: TimeoutError"


async def test_llm_error_marks_run_error() -> None:
    class Failing(StubLlm):
        async def complete(
            self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
        ) -> LlmReply:
            raise LlmError("provider returned HTTP 429")

    service = _service(llm=Failing([]))

    run = await service.wait(service.start_llm("t").id)

    assert run.status is RunStatus.ERROR
    assert run.steps[-1].text == "Ошибка LLM: provider returned HTTP 429"


def test_llm_mode_needs_llm() -> None:
    with pytest.raises(LlmNotConfiguredError):
        _service().start_llm("t")


async def test_aclose_cancels_running() -> None:
    blocking = Blocking()
    service = _service(blocking)
    run = service.start_scenario("blocking")
    await asyncio.sleep(0)

    await service.aclose()

    assert run.status is RunStatus.ERROR
    assert run.steps[-1].text == "Запуск остановлен"


def test_repository_keeps_running_and_evicts_finished() -> None:
    repo = MemoryRunRepository(max_runs=2)
    first = Run("run_1", RunMode.SCENARIO, T0)
    second = Run("run_2", RunMode.SCENARIO, T0)
    second.finish(T0)
    repo.add(first)
    repo.add(second)

    repo.add(Run("run_3", RunMode.SCENARIO, T0))

    assert [r.id for r in repo.recent(10)] == ["run_3", "run_1"]


def test_run_closes_once() -> None:
    run = Run("run_1", RunMode.LLM, T0)
    run.finish(T0)
    run.fail(T0, "late")

    assert run.status is RunStatus.DONE


async def test_gateway_client_encodes_path_values() -> None:
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.url.raw_path.decode())
        assert request.headers["X-Agent-Key"] == "k"
        return httpx2.Response(404, json={"error": {"code": "not_found"}})

    client = HttpGatewayClient("http://gw", "k", transport=httpx2.MockTransport(handler))
    await client.get_intent("../admin/summary")
    await client.read("bank", "accounts?x=1")
    await client.aclose()

    assert seen == [
        "/v1/intents/%2E%2E%2Fadmin%2Fsummary",
        "/v1/read/bank/accounts%3Fx%3D1",
    ]


async def test_gateway_client_marks_calls_with_run_session() -> None:
    sessions: list[str | None] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sessions.append(request.headers.get("X-Agent-Session"))
        return httpx2.Response(200, json={"items": []})

    client = HttpGatewayClient("http://gw", "k", transport=httpx2.MockTransport(handler))
    await client.for_session("run_1").list_actions()
    await client.for_session("run_2").list_actions()
    await client.list_actions()
    await client.aclose()

    assert sessions == ["run_1", "run_2", None]


async def test_gateway_client_unavailable() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    client = HttpGatewayClient("http://gw", "k", transport=httpx2.MockTransport(handler))

    with pytest.raises(GatewayUnavailableError):
        await client.list_actions()
    await client.aclose()


async def test_llm_client_parses_tool_calls() -> None:
    sent: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/openai/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer llm-key"
        sent.append(json.loads(request.content))
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read", "arguments": '{"connector":"crm"}'},
                },
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "list_actions", "arguments": "{}"},
                    "extra_content": {"google": {"thought_signature": "sig"}},
                },
            ],
        }
        return httpx2.Response(200, json={"choices": [{"message": message}]})

    llm = OpenAiCompatibleLlm(
        "https://api.example/openai/v1", "llm-key", "m", transport=httpx2.MockTransport(handler)
    )
    reply = await llm.complete([{"role": "user", "content": "hi"}], [])
    await llm.aclose()

    assert reply.content is None
    assert [(c.id, c.name, c.arguments, c.extra) for c in reply.tool_calls] == [
        ("c1", "read", '{"connector":"crm"}', None),
        ("c2", "list_actions", "{}", {"google": {"thought_signature": "sig"}}),
    ]
    assert sent[0]["model"] == "m"


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _ok() -> httpx2.Response:
    return httpx2.Response(200, json={"choices": [{"message": {"content": "done"}}]})


def _scripted_llm(
    *responses: httpx2.Response | Exception,
) -> tuple[OpenAiCompatibleLlm, Sleeps, list[int]]:
    queue = list(responses)
    sent: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(1)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    sleeps = Sleeps()
    llm = OpenAiCompatibleLlm(
        "https://x/v1", "llm-key", "m", transport=httpx2.MockTransport(handler), sleep=sleeps
    )
    return llm, sleeps, sent


@pytest.mark.parametrize(
    ("first", "pause"),
    [
        (httpx2.Response(503), 1.0),
        (httpx2.Response(429, headers={"retry-after": "2"}), 2.0),
        (httpx2.Response(429, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}), 1.0),
        (httpx2.Response(400, json={"error": {"code": "tool_use_failed"}}), 1.0),
        (httpx2.ConnectError("refused"), 1.0),
    ],
    ids=["unavailable", "rate-limited", "retry-after-date", "groq-bad-tool-call", "connect-error"],
)
async def test_llm_client_retries_transient_failures(
    first: httpx2.Response | Exception, pause: float
) -> None:
    llm, sleeps, sent = _scripted_llm(first, _ok())

    reply = await llm.complete([], [])
    await llm.aclose()

    assert reply.content == "done"
    assert sleeps.calls == [pause]
    assert len(sent) == 2


@pytest.mark.parametrize(
    ("response", "pauses"),
    [
        (httpx2.Response(503), [1.0, 3.0]),
        (httpx2.Response(429, headers={"retry-after": "60"}), []),
        (httpx2.Response(400, json={"error": {"code": "invalid_request_error"}}), []),
        (httpx2.ReadTimeout("slow"), []),
    ],
    ids=["gives-up", "quota-exhausted", "bad-request", "timeout"],
)
async def test_llm_client_stops_retrying(
    response: httpx2.Response | Exception, pauses: list[float]
) -> None:
    llm, sleeps, sent = _scripted_llm(response)

    with pytest.raises(LlmError):
        await llm.complete([], [])
    await llm.aclose()

    assert sleeps.calls == pauses
    assert len(sent) == len(pauses) + 1


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (429, {"error": {"message": "echo: llm-key"}}, "provider returned HTTP 429"),
        (200, {"choices": []}, "unexpected provider response"),
        (200, {"choices": [{"message": "text"}]}, "unexpected provider response"),
    ],
)
async def test_llm_client_errors(status: int, body: object, message: str) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, json=body)

    llm = OpenAiCompatibleLlm(
        "https://x/v1",
        "llm-key",
        "m",
        transport=httpx2.MockTransport(handler),
        sleep=Sleeps(),
    )
    with pytest.raises(LlmError) as raised:
        await llm.complete([], [])
    await llm.aclose()

    assert str(raised.value) == message
    assert "llm-key" not in str(raised.value)
