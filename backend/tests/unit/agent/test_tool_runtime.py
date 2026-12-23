from __future__ import annotations

from typing import Any

import pytest

from aff.agent.application.tool_runtime import ToolOutcome, ToolRuntime
from aff.agent.domain.ports import GatewayReply, GatewayUnavailableError
from aff.agent.domain.run import GatewayOutcome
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
            {"intent": {"id": "int_1", "status": "approved"}, "token": "SECRET.TOKEN"},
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
