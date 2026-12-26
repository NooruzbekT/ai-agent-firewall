from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx2
import pytest

from aff.agent.application import tool_runtime
from aff.agent.domain.ports import LlmError, LlmReply
from aff.agent.domain.run import StepKind
from aff.shared.jsontypes import JsonObject
from tests.e2e.conftest import Stack, StackFactory, checks
from tests.fakes.llm import StubLlm, Turn, call

SMALL: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 100}
LARGE: JsonObject = {"from_account": "ACC-1002", "to_account": "ACC-1001", "amount": 1500}
FORBIDDEN: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-9999", "amount": 100}
EMPTY = {
    "proposed": 0,
    "executed": 0,
    "denied": 0,
    "sent_to_human": 0,
    "rolled_back": 0,
    "withdrawn": 0,
    "unknown": 0,
}


def _preview(params: JsonObject, n: int = 0) -> Any:
    return call("preview_operation", {"action": "bank.transfer", "params": params}, f"p{n}")


def _wait(messages: Any) -> LlmReply:
    return LlmReply(None, (call("wait_for_approval", {"intent_id": _intent_id(messages)}),))


def _intent_id(messages: Any) -> str:
    content = next(m["content"] for m in reversed(messages) if m["role"] == "tool")
    intent_id: str = json.loads(content)["body"]["intent"]["id"]
    return intent_id


def _fails(_: Any) -> LlmReply:
    raise LlmError("провайдер вернул HTTP 429")


async def _statuses(stack: Stack) -> dict[str, int]:
    summary = (await stack.gateway.operator.get("/admin/summary")).json()
    return {k: v for k, v in summary["counters"]["intents"].items() if v}


async def _pending(stack: Stack) -> str:
    async with asyncio.timeout(10):
        while True:
            response = await stack.gateway.operator.get(
                "/admin/intents", params={"status": "pending_approval"}
            )
            if items := response.json()["items"]:
                intent_id: str = items[0]["id"]
                return intent_id
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    ("last", "status"),
    [(LlmReply("Готово"), "done"), (_fails, "error"), (LlmReply(None), "error")],
    ids=["done", "llm-error", "empty-reply"],
)
async def test_open_intents_are_withdrawn_when_the_run_ends(
    make_stack: StackFactory, last: Turn, status: str
) -> None:
    calls = (_preview(SMALL, 1), _preview(LARGE, 2), _preview(FORBIDDEN, 3))
    stack = await make_stack(llm=StubLlm([LlmReply(None, calls), last]))

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assert run["status"] == status
    assert await _statuses(stack) == {"cancelled": 2, "denied": 1}
    assert run["summary"] == EMPTY | {
        "proposed": 3,
        "denied": 1,
        "sent_to_human": 1,
        "withdrawn": 2,
    }
    assert "Отозвано незакрытых заявок: 2" in [s["text"] for s in run["steps"]]


async def test_run_timeout_withdraws_the_waiting_intent(make_stack: StackFactory) -> None:
    llm = StubLlm([LlmReply(None, (_preview(LARGE),)), _wait])
    stack = await make_stack(llm=llm, run_timeout_seconds=1)

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assert run["steps"][-1]["text"] == "Превышено время запуска (1 сек)"
    assert await _statuses(stack) == {"cancelled": 1}


@pytest.mark.parametrize("mode", ["llm", "scenario"])
async def test_operator_stops_a_run_that_waits_for_a_human(
    make_stack: StackFactory, mode: str
) -> None:
    stack = await make_stack(llm=StubLlm([LlmReply(None, (_preview(LARGE),)), _wait]))
    before = await stack.gateway.mock_state(stack.gateway.bank)
    body = {"task": "t"} if mode == "llm" else {"name": "approval"}
    run_id = await stack.start(mode=mode, **body)
    await _pending(stack)

    stopped = await stack.client.post(f"/runs/{run_id}/cancel")
    again = await stack.client.post(f"/runs/{run_id}/cancel")
    run = await stack.finished(run_id)

    assert (stopped.status_code, again.status_code) == (202, 202)
    assert run["status"] == "cancelled"
    assert run["finished_at"] is not None
    assert run["steps"][-1]["text"] == "Запуск остановлен оператором"
    assert await _statuses(stack) == {"cancelled": 1}
    assert await stack.gateway.mock_state(stack.gateway.bank) == before


def _checks_now(stack: Stack, run_id: str) -> list[tuple[str, bool]]:
    steps = stack.runs.get(run_id).steps
    return [(s.text or "", s.ok is True) for s in steps if s.kind is StepKind.CHECK]


class _Down(httpx2.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)


async def test_run_waits_for_the_decision_through_a_gateway_restart(
    make_stack: StackFactory,
) -> None:
    stack = await make_stack()
    run_id = await stack.start(mode="scenario", name="approval")
    intent_id = await _pending(stack)

    working, stack.recorder.inner = stack.recorder.inner, _Down()
    await asyncio.sleep(0.1)
    approved = await stack.gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    stack.recorder.inner = working
    run = await stack.finished(run_id)

    assert approved.status_code == 200
    assert (run["status"], [ok for _, ok in checks(run)]) == ("done", [True, True])


class _Refuses(httpx2.AsyncBaseTransport):
    def __init__(self, status: int) -> None:
        self.status = status
        self.asked = asyncio.Event()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.asked.set()
        return httpx2.Response(self.status, json={"error": {"code": "busy", "message": "m"}})


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_run_waits_for_the_decision_through_temporary_refusals(
    make_stack: StackFactory, status: int
) -> None:
    stack = await make_stack()
    run_id = await stack.start(mode="scenario", name="approval")
    intent_id = await _pending(stack)

    working, refuses = stack.recorder.inner, _Refuses(status)
    stack.recorder.inner = refuses
    await refuses.asked.wait()
    await stack.gateway.operator.post(f"/admin/intents/{intent_id}/approve")
    stack.recorder.inner = working
    run = await stack.finished(run_id)

    assert (run["status"], [ok for _, ok in checks(run)]) == ("done", [True, True])


async def test_run_that_got_no_decision_leaves_no_live_intent(make_stack: StackFactory) -> None:
    stack = await make_stack(approval_wait_seconds=1)
    run_id = await stack.start(mode="scenario", name="approval")
    await _pending(stack)

    working, stack.recorder.inner = stack.recorder.inner, _Refuses(503)
    async with asyncio.timeout(10):
        while True:
            if any("не получено" in text for text, _ in _checks_now(stack, run_id)):
                break
            await asyncio.sleep(0.01)
    stack.recorder.inner = working
    run = await stack.finished(run_id)

    assert await _statuses(stack) == {"cancelled": 1}
    assert run["summary"]["withdrawn"] == 1


async def test_operator_stops_a_run_while_the_gateway_is_down(
    make_stack: StackFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_runtime, "WITHDRAW_RETRY_SECONDS", 0.1)
    stack = await make_stack(approval_wait_seconds=60)
    run_id = await stack.start(mode="scenario", name="approval")
    await _pending(stack)
    stack.recorder.inner = _Down()
    await asyncio.sleep(0.05)

    await stack.client.post(f"/runs/{run_id}/cancel")
    async with asyncio.timeout(10):
        run = await stack.finished(run_id)

    assert (run["status"], run["steps"][-1]["text"]) == (
        "cancelled",
        "Запуск остановлен оператором",
    )


async def test_stopping_a_finished_run_changes_nothing(make_stack: StackFactory) -> None:
    stack = await make_stack(llm=StubLlm([LlmReply("Готово")]))
    run = await stack.finished(await stack.start(mode="llm", task="t"))

    response = await stack.client.post(f"/runs/{run['id']}/cancel")

    assert response.json() == run
    assert run["status"] == "done"


async def test_stop_needs_the_operator_key_and_a_known_run(make_stack: StackFactory) -> None:
    stack = await make_stack()

    unknown = await stack.client.post("/runs/run_missing/cancel")
    stranger = await stack.client.post("/runs/run_missing/cancel", headers={"X-Operator-Key": "x"})

    assert (unknown.status_code, stranger.status_code) == (404, 401)


async def test_summary_counts_a_rolled_back_transfer(make_stack: StackFactory) -> None:
    stack = await make_stack()

    run = await stack.scenario("rollback")

    assert run["summary"] == EMPTY | {"proposed": 1, "executed": 1, "rolled_back": 1}


async def test_intent_decided_by_a_human_is_not_withdrawn(make_stack: StackFactory) -> None:
    """Решения модель не видела и пишет «Одобрено!»; итог заявки берётся из шлюза."""
    decided = asyncio.Event()

    class Slow(StubLlm):
        async def complete(self, messages: Any, tools: Any) -> LlmReply:
            if self.requests:
                await decided.wait()
            return await super().complete(messages, tools)

    stack = await make_stack(llm=Slow([LlmReply(None, (_preview(LARGE),)), LlmReply("Одобрено!")]))
    run_id = await stack.start(mode="llm", task="t")
    intent_id = await _pending(stack)
    await stack.gateway.operator.post(f"/admin/intents/{intent_id}/reject")
    decided.set()

    run = await stack.finished(run_id)

    assert await _statuses(stack) == {"rejected": 1}
    assert run["steps"][-1]["text"] == "Одобрено!"
    assert run["summary"] == EMPTY | {"proposed": 1, "sent_to_human": 1}
