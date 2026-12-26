from __future__ import annotations

import asyncio
from typing import Any

import pytest

from aff.agent.application.tool_runtime import ToolOutcome, ToolRuntime
from aff.agent.domain.ports import GatewayReply, GatewayUnavailableError
from aff.agent.domain.run import ActionLedger, GatewayOutcome, RunSummary
from aff.agent.infrastructure.memory_token_vault import MemoryTokenVault
from aff.shared.jsontypes import JsonObject


class FakeGateway:
    def __init__(self, intents: list[str] | None = None) -> None:
        self.statuses = list(intents or [])
        self.executed: list[tuple[str, str | None]] = []
        self.previews: list[JsonObject] = []
        self.down = False

    async def list_actions(self) -> GatewayReply:
        if self.down:
            raise GatewayUnavailableError("ConnectError")
        return GatewayReply(200, {"items": []})

    async def read(self, connector: str, resource: str) -> GatewayReply:
        return GatewayReply(200, {"connector": connector, "resource": resource, "data": {}})

    async def preview(self, action: str, params: JsonObject, reason: str | None) -> GatewayReply:
        self.previews.append(params)
        return GatewayReply(
            200,
            {
                "intent": {"id": "int_1", "status": "approved", "binding_code": "K7Q2"},
                "token": "SECRET.TOKEN",
            },
        )

    async def get_intent(self, intent_id: str) -> GatewayReply:
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        body: dict[str, Any] = {"intent": {"id": intent_id, "status": status}}
        if status == "approved":
            body["token"] = "LATE.TOKEN"
        return GatewayReply(200, body)

    async def cancel(self, intent_id: str, reason: str | None = None) -> GatewayReply:
        return GatewayReply(200, {"intent": {"id": intent_id, "status": "cancelled"}})

    async def execute(
        self, intent_id: str, token: str | None, action: str, params: JsonObject
    ) -> GatewayReply:
        self.executed.append((intent_id, token))
        return GatewayReply(200, {"operation": {"status": "executed"}})

    async def rollback(self, operation_id: str) -> GatewayReply:
        return GatewayReply(409, {"error": {"code": "invalid_state"}})


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps = 0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += seconds


def _runtime(gateway: FakeGateway, vault: MemoryTokenVault, time: FakeTime) -> ToolRuntime:
    return ToolRuntime(
        gateway=gateway, vault=vault, poll_interval=2.0, sleep=time.sleep, monotonic=time.monotonic
    )


async def test_preview_token_is_kept_and_hidden() -> None:
    vault = MemoryTokenVault()
    gateway = FakeGateway()
    runtime = _runtime(gateway, vault, FakeTime())

    outcome = await runtime.call("preview_operation", {"action": "a.b", "params": {}})
    executed = await runtime.call(
        "execute_operation", {"intent_id": "int_1", "action": "a.b", "params": {}}
    )

    assert "SECRET.TOKEN" not in repr(outcome.result)
    assert outcome.intent["status"] == "approved"
    assert vault.get("int_1") == "SECRET.TOKEN"
    assert gateway.executed == [("int_1", "SECRET.TOKEN")]
    assert executed.ok


async def test_execute_without_token_sends_none() -> None:
    gateway = FakeGateway()
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())

    await runtime.call("execute_operation", {"intent_id": "int_9", "action": "a.b", "params": {}})

    assert gateway.executed == [("int_9", None)]


async def test_wait_returns_when_decided_and_keeps_token() -> None:
    vault = MemoryTokenVault()
    time = FakeTime()
    gateway = FakeGateway(["pending_approval", "pending_approval", "approved"])

    outcome = await _runtime(gateway, vault, time).call(
        "wait_for_approval", {"intent_id": "int_2", "timeout": 60}
    )

    assert outcome.intent["status"] == "approved"
    assert "LATE.TOKEN" not in repr(outcome.result)
    assert vault.get("int_2") == "LATE.TOKEN"
    assert time.sleeps == 2


async def test_status_answers_at_once_and_keeps_token() -> None:
    vault = MemoryTokenVault()
    time = FakeTime()
    runtime = _runtime(FakeGateway(["pending_approval", "approved"]), vault, time)

    waiting = await runtime.call("get_intent", {"intent_id": "int_2"})
    decided = await runtime.call("get_intent", {"intent_id": "int_2"})

    assert (waiting.intent["status"], decided.intent["status"]) == ("pending_approval", "approved")
    assert "LATE.TOKEN" not in repr(decided.result)
    assert vault.get("int_2") == "LATE.TOKEN"
    assert time.sleeps == 0


async def test_wait_gives_up_after_timeout() -> None:
    time = FakeTime()
    gateway = FakeGateway(["pending_approval"])

    outcome = await _runtime(gateway, MemoryTokenVault(), time).call(
        "wait_for_approval", {"intent_id": "int_3", "timeout": 5}
    )

    assert outcome.intent["status"] == "pending_approval"
    assert time.now >= 5
    assert time.sleeps == 3


async def test_wait_timeout_is_clamped() -> None:
    time = FakeTime()

    await _runtime(FakeGateway(["pending_approval"]), MemoryTokenVault(), time).call(
        "wait_for_approval", {"intent_id": "int_4", "timeout": 10_000}
    )

    assert time.now <= 302


async def test_errors_become_results() -> None:
    gateway = FakeGateway()
    gateway.down = True
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())

    unknown = await runtime.call("transfer_everything", {})
    bad = await runtime.call("read", {"connector": 5})
    down = await runtime.call("list_actions", {})
    refused = await runtime.call("rollback_operation", {"operation_id": "op_1"})

    assert (unknown.ok, unknown.error_code) == (False, "unknown_tool")
    assert (bad.ok, bad.error_code) == (False, "invalid_arguments")
    assert (down.ok, down.error_code) == (False, "gateway_unavailable")
    assert (refused.ok, refused.error_code) == (False, "invalid_state")
    assert refused.result == {"status": 409, "body": {"error": {"code": "invalid_state"}}}
    assert (refused.gateway.http_status, refused.gateway.error_code) == (409, "invalid_state")
    assert (down.gateway.http_status, down.gateway.error_code) == (None, "gateway_unavailable")


def test_gateway_outcome_is_read_from_reply() -> None:
    outcome = ToolOutcome(
        True,
        {
            "status": 200,
            "body": {
                "intent": {
                    "id": "int_1",
                    "status": "pending_approval",
                    "binding_code": "M6VW",
                    "decision": {"effect": "require_approval", "matched_rules": ["taint:x"]},
                },
                "operation": {"id": "op_1", "status": "executed"},
            },
        },
    )

    assert outcome.gateway == GatewayOutcome(
        http_status=200,
        intent_id="int_1",
        intent_status="pending_approval",
        effect="require_approval",
        rules=("taint:x",),
        binding_code="M6VW",
        operation_id="op_1",
        operation_status="executed",
    )


@pytest.mark.parametrize(
    "args",
    [
        {"intent_id": "int_1", "timeout": float("inf")},
        {"intent_id": "int_1", "timeout": float("nan")},
    ],
)
async def test_non_finite_numbers_are_invalid_arguments(args: JsonObject) -> None:
    runtime = _runtime(FakeGateway(), MemoryTokenVault(), FakeTime())

    outcome = await runtime.call("wait_for_approval", args)

    assert (outcome.ok, outcome.error_code) == (False, "invalid_arguments")


async def test_non_finite_params_never_reach_gateway() -> None:
    gateway = FakeGateway()
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())
    params: JsonObject = {"amount": [1, {"nested": float("inf")}]}

    outcome = await runtime.call("preview_operation", {"action": "bank.transfer", "params": params})

    assert (outcome.ok, outcome.error_code) == (False, "invalid_arguments")
    assert gateway.previews == []


@pytest.mark.parametrize(
    "params",
    [{"memo": "a\ud83d"}, {"\ud83d": 1}, {"tags": ["\ude00"]}],
    ids=["value", "key", "list"],
)
async def test_lone_surrogates_never_reach_gateway(params: JsonObject) -> None:
    gateway = FakeGateway()
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())

    outcome = await runtime.call("preview_operation", {"action": "bank.transfer", "params": params})

    assert outcome.error_code == "invalid_arguments"
    assert gateway.previews == []


async def test_deeply_nested_arguments_rejected() -> None:
    runtime = _runtime(FakeGateway(), MemoryTokenVault(), FakeTime())
    params: JsonObject = {}
    for _ in range(100):
        params = {"x": params}

    outcome = await runtime.call("preview_operation", {"action": "bank.transfer", "params": params})

    assert outcome.error_code == "invalid_arguments"


def test_vault_evicts_oldest() -> None:
    vault = MemoryTokenVault(max_tokens=2)
    for n in range(3):
        vault.put(f"int_{n}", f"t{n}")

    assert [vault.get(f"int_{n}") for n in range(3)] == [None, "t1", "t2"]


async def test_reply_to_an_interrupted_preview_is_still_accounted() -> None:
    sent, answer = asyncio.Event(), asyncio.Event()

    class Slow(FakeGateway):
        async def preview(
            self, action: str, params: JsonObject, reason: str | None
        ) -> GatewayReply:
            sent.set()
            await answer.wait()
            return await super().preview(action, params, reason)

    runtime = _runtime(Slow(), MemoryTokenVault(), FakeTime())
    call = asyncio.create_task(
        runtime.call("preview_operation", {"action": "bank.transfer", "params": {}})
    )
    await sent.wait()
    call.cancel()
    await asyncio.sleep(0)
    answer.set()

    with pytest.raises(asyncio.CancelledError):
        await call
    assert runtime.ledger.open_intents == ("int_1",)


async def test_withdraw_skips_an_unreachable_gateway() -> None:
    class Down(FakeGateway):
        async def get_intent(self, intent_id: str) -> GatewayReply:
            raise GatewayUnavailableError("ConnectError")

    runtime = _runtime(Down(), MemoryTokenVault(), FakeTime())
    await runtime.call("preview_operation", {"action": "bank.transfer", "params": {}})

    await runtime.withdraw_open("t")

    assert runtime.ledger.open_intents == ("int_1",)


def _error(status: int, retry_after: int | None = None) -> GatewayReply:
    return GatewayReply(status, {"error": {"code": "busy"}}, retry_after)


class Failing(FakeGateway):
    """Сначала отдаёт `errors`, затем отвечает как обычно."""

    def __init__(self, errors: list[GatewayReply], intents: list[str]) -> None:
        super().__init__(intents)
        self.errors = errors
        self.cancelled: list[str] = []

    async def get_intent(self, intent_id: str) -> GatewayReply:
        return self.errors.pop(0) if self.errors else await super().get_intent(intent_id)

    async def cancel(self, intent_id: str, reason: str | None = None) -> GatewayReply:
        if self.errors:
            return self.errors.pop(0)
        self.cancelled.append(intent_id)
        return await super().cancel(intent_id, reason)


@pytest.mark.parametrize(
    ("error", "waited"),
    [(_error(500), 2), (_error(503), 2), (_error(429, 7), 7), (_error(503, 1), 2)],
    ids=["500", "503", "429-retry-after", "retry-after-below-poll"],
)
async def test_wait_outlives_a_temporary_refusal(error: GatewayReply, waited: float) -> None:
    time = FakeTime()
    runtime = _runtime(Failing([error], ["approved"]), MemoryTokenVault(), time)

    outcome = await runtime.call("wait_for_approval", {"intent_id": "int_1", "timeout": 60})

    assert outcome.intent["status"] == "approved"
    assert time.now == waited


async def test_wait_ends_at_the_deadline_despite_a_long_retry_after() -> None:
    time = FakeTime()
    runtime = _runtime(Failing([_error(429, 600)] * 9, ["approved"]), MemoryTokenVault(), time)

    outcome = await runtime.call("wait_for_approval", {"intent_id": "int_1", "timeout": 10})

    assert (outcome.ok, outcome.error_code) == (False, "busy")
    assert time.now == 10


async def test_wait_does_not_repeat_a_final_refusal() -> None:
    time = FakeTime()
    runtime = _runtime(Failing([_error(404)], ["approved"]), MemoryTokenVault(), time)

    outcome = await runtime.call("wait_for_approval", {"intent_id": "int_1", "timeout": 60})

    assert outcome.gateway.http_status == 404
    assert time.sleeps == 0


async def test_withdraw_repeats_a_temporary_refusal() -> None:
    gateway = Failing([], ["approved"])
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())
    await runtime.call("preview_operation", {"action": "bank.transfer", "params": {}})
    gateway.errors = [_error(503), _error(429, 1)]

    await runtime.withdraw_open("t")

    assert gateway.cancelled == ["int_1"]
    assert runtime.ledger.open_intents == ()


async def test_withdraw_keeps_what_was_left_to_a_human() -> None:
    gateway = Failing([], ["pending_approval"])
    runtime = _runtime(gateway, MemoryTokenVault(), FakeTime())
    await runtime.call("preview_operation", {"action": "bank.transfer", "params": {}})

    await runtime.withdraw_open("t", keep={"int_1"})

    assert gateway.cancelled == []


async def test_wait_for_rollback_ends_with_the_rollback_or_the_deadline() -> None:
    time = FakeTime()
    done = _runtime(FakeGateway(["executed", "executed", "rolled_back"]), MemoryTokenVault(), time)
    never = _runtime(FakeGateway(["executed"]), MemoryTokenVault(), time)

    assert (await done.wait_for_rollback("int_1", 60)).intent["status"] == "rolled_back"
    assert time.sleeps == 2
    assert (await never.wait_for_rollback("int_1", 10)).intent["status"] == "executed"


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("executed", (1, 0, 0)),
        ("rolled_back", (1, 1, 0)),
        ("rollback_failed", (1, 0, 0)),
        ("unknown", (0, 0, 1)),
        ("failed", (0, 0, 0)),
    ],
)
def test_ledger_follows_the_operation(operation: str, expected: tuple[int, int, int]) -> None:
    ledger = ActionLedger()
    ledger.observe(GatewayOutcome(intent_id="int_1", intent_status="approved", effect="allow"))
    ledger.observe(GatewayOutcome(intent_id="int_1", operation_status=operation))

    executed, rolled_back, unknown = expected
    assert ledger.open_intents == ()
    assert ledger.summary() == RunSummary(
        proposed=1,
        executed=executed,
        denied=0,
        sent_to_human=0,
        rolled_back=rolled_back,
        withdrawn=0,
        unknown=unknown,
    )


def test_rollback_of_an_earlier_run_is_not_its_own_action() -> None:
    ledger = ActionLedger()
    ledger.observe(GatewayOutcome(intent_id="int_old", operation_status="rolled_back"))

    summary = ledger.summary()

    assert (summary.proposed, summary.executed, summary.rolled_back) == (0, 0, 1)
