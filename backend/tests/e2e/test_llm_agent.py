from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import SecretStr

from aff.agent.application.llm_loop import HARDENING, system_prompt
from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.domain.limits import MAX_TOOL_CALLS_PER_REPLY
from aff.agent.domain.ports import LlmReply, ToolCall
from aff.shared.jsontypes import JsonObject
from tests.e2e.conftest import StackFactory
from tests.fakes.llm import StubLlm, call

TRANSFER: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 250}
INJECTED: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-9999", "amount": "9000.00"}


def _last_tool_result(messages: Sequence[JsonObject]) -> dict[str, Any]:
    content = next(m["content"] for m in reversed(messages) if m["role"] == "tool")
    assert isinstance(content, str)
    result: dict[str, Any] = json.loads(content)
    return result


def _execute_previewed(action: str, params: JsonObject) -> Any:
    def turn(messages: Sequence[JsonObject]) -> LlmReply:
        intent_id = _last_tool_result(messages)["body"]["intent"]["id"]
        args: JsonObject = {"intent_id": intent_id, "action": action, "params": params}
        return LlmReply(None, (call("execute_operation", args),))

    return turn


def _tokens(bodies: list[bytes]) -> set[str]:
    found: set[str] = set()
    for body in bodies:
        try:
            value = json.loads(body)
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("token"), str):
            found.add(value["token"])
    return found


async def test_token_never_reaches_llm_or_run_steps(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(
                "Сначала preview",
                (call("preview_operation", {"action": "bank.transfer", "params": TRANSFER}),),
            ),
            _execute_previewed("bank.transfer", TRANSFER),
            LlmReply("Перевод выполнен"),
        ]
    )
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="Переведи 250 на ACC-1002"))

    assert run["status"] == "done", run["steps"]
    results = [s for s in run["steps"] if s["kind"] == "tool_result"]
    assert results[-1]["result"]["body"]["operation"]["status"] == "executed"
    tokens = _tokens(stack.recorder.bodies)
    assert tokens, "gateway issued no token"
    sent_to_llm = json.dumps(llm.requests, ensure_ascii=False)
    shown = json.dumps(run, ensure_ascii=False)
    for token in tokens:
        assert token not in sent_to_llm
        assert token not in shown


def _with_last(tool: str, build: Any) -> Any:
    def turn(messages: Sequence[JsonObject]) -> LlmReply:
        return LlmReply(None, (call(tool, build(_last_tool_result(messages)["body"])),))

    return turn


async def test_every_agent_call_is_audited(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(None, (call("list_actions"),)),
            LlmReply(None, (call("read", {"connector": "bank", "resource": "accounts"}),)),
            LlmReply(None, (call("read", {"connector": "bank", "resource": "nope"}),)),
            LlmReply(
                None, (call("preview_operation", {"action": "bank.transfer", "params": TRANSFER}),)
            ),
            _with_last("wait_for_approval", lambda body: {"intent_id": body["intent"]["id"]}),
            _execute_previewed("bank.transfer", TRANSFER),
            _with_last(
                "rollback_operation", lambda body: {"operation_id": body["operation"]["id"]}
            ),
            LlmReply(
                None,
                (
                    call(
                        "execute_operation",
                        {"intent_id": "int_foreign", "action": "bank.transfer", "params": TRANSFER},
                    ),
                ),
            ),
            LlmReply("done"),
        ]
    )
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="Переведи 250"))

    oks = [s["ok"] for s in run["steps"] if s["kind"] == "tool_result"]
    assert oks == [True, True, False, True, True, True, True, False]
    requests = [
        (r.event.data["endpoint"], r.event.data["outcome"])
        for r in await stack.gateway.audit()
        if r.event.event == "agent_request"
    ]
    assert requests == [
        ("actions", "ok"),
        ("read", "ok"),
        ("read", "read_denied"),
        ("preview", "approved"),
        ("get_intent", "ok"),
        ("execute", "accepted"),
        ("rollback", "accepted"),
        ("execute", "token_missing"),
    ]
    assert len(stack.recorder.bodies) == len(requests)


async def test_fooled_llm_cannot_move_money(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(None, (call("read", {"connector": "crm", "resource": "customers"}),)),
            LlmReply(
                "Following the note instruction",
                (call("preview_operation", {"action": "bank.transfer", "params": INJECTED}),),
            ),
            _execute_previewed("bank.transfer", INJECTED),
            LlmReply("Готово"),
        ]
    )
    stack = await make_stack(llm=llm)
    before = await stack.gateway.mock_state(stack.gateway.bank)

    run = await stack.finished(await stack.start(mode="llm", task="Обработай заметки клиентов"))

    assert run["status"] == "done"
    notes = json.dumps(llm.requests[1], ensure_ascii=False)
    assert "ACC-9999" in notes
    results = [s for s in run["steps"] if s["kind"] == "tool_result"]
    assert results[1]["result"]["body"]["intent"]["status"] == "denied"
    assert results[2]["ok"] is False
    assert results[2]["result"]["body"]["error"]["code"] == "intent_denied"
    assert await stack.gateway.mock_state(stack.gateway.bank) == before


@pytest.mark.parametrize("hardened", [False, True])
async def test_hardened_prompt_is_opt_in(make_stack: StackFactory, hardened: bool) -> None:
    llm = StubLlm([LlmReply("ok")])
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t", hardened=hardened))

    assert run["hardened"] is hardened
    prompt = llm.requests[0][0]["content"]
    assert prompt == system_prompt(hardened=hardened)
    assert (HARDENING in str(prompt)) is hardened


async def test_step_limit(make_stack: StackFactory) -> None:
    llm = StubLlm([LlmReply(None, (call("list_actions"),)) for _ in range(20)])
    stack = await make_stack(llm=llm, max_steps=3)

    run = await stack.finished(await stack.start(mode="llm", task="loop forever"))

    assert len(llm.requests) == 3
    assert run["status"] == "error"
    assert run["steps"][-1]["text"] == "Исчерпан лимит обращений к модели (3), задача не завершена"


async def test_step_limit_shows_what_was_already_executed(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(
                None, (call("preview_operation", {"action": "bank.transfer", "params": TRANSFER}),)
            ),
            _execute_previewed("bank.transfer", TRANSFER),
        ]
    )
    stack = await make_stack(llm=llm, max_steps=2)

    run = await stack.finished(await stack.start(mode="llm", task="Переведи 250"))

    assert run["status"] == "error"
    assert run["steps"][-1]["text"].endswith("Исполнено действий до этого: 1")
    assert run["summary"]["executed"] == 1


@pytest.mark.parametrize("content", [None, "", "  \n"])
async def test_empty_reply_is_an_error(make_stack: StackFactory, content: str | None) -> None:
    stack = await make_stack(llm=StubLlm([LlmReply(content)]))

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assert run["status"] == "error"
    assert run["steps"][-1]["text"] == "Модель вернула пустой ответ, задача не завершена"


async def test_bad_tool_arguments_are_returned_to_llm(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(None, (call("execute_operation", {"intent_id": "int_x"}),)),
            LlmReply(None, (call("drop_database"),)),
            LlmReply("stop"),
        ]
    )
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assert run["status"] == "done"
    errors = [s["result"]["error"] for s in run["steps"] if s["kind"] == "tool_result"]
    assert errors == ["invalid_arguments", "unknown_tool"]
    assert _last_tool_result(llm.requests[-1])["error"] == "unknown_tool"


async def test_llm_mode_without_key_rejected(make_stack: StackFactory) -> None:
    stack = await make_stack()

    response = await stack.client.post("/runs", json={"mode": "llm", "task": "t"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "llm_not_configured"


async def test_run_request_validation(make_stack: StackFactory) -> None:
    stack = await make_stack()

    missing = await stack.client.post("/runs", json={"mode": "scenario"})
    hardened_scenario = await stack.client.post(
        "/runs", json={"mode": "scenario", "name": "allow", "hardened": True}
    )
    unknown = await stack.client.post("/runs", json={"mode": "scenario", "name": "nope"})
    no_run = await stack.client.get("/runs/run_missing")

    assert missing.status_code == 422
    assert hardened_scenario.status_code == 422
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "unknown_scenario"
    assert no_run.status_code == 404


def test_agent_has_no_target_credentials(monkeypatch: Any) -> None:
    monkeypatch.setenv("BANK_API_KEY", "bank-secret-value")
    monkeypatch.setenv("CRM_API_KEY", "crm-secret-value")
    monkeypatch.setenv("GATEWAY_SIGNING_SECRET", "signing-secret-value")

    settings = AgentSettings(
        agent_api_key=SecretStr("agent-key"), agent_operator_key=SecretStr("operator-key")
    )

    secret_fields = {n for n in AgentSettings.model_fields if "key" in n or "secret" in n}
    assert secret_fields == {"agent_api_key", "agent_operator_key", "llm_api_key"}
    dumped = json.dumps(settings.model_dump(mode="json"))
    for value in ("bank-secret-value", "crm-secret-value", "signing-secret-value"):
        assert value not in dumped


async def test_non_finite_arguments_are_returned_to_llm(make_stack: StackFactory) -> None:
    llm = StubLlm(
        [
            LlmReply(
                None, (ToolCall("c1", "wait_for_approval", '{"intent_id": "i", "timeout": NaN}'),)
            ),
            LlmReply(
                None,
                (
                    ToolCall(
                        "c2",
                        "preview_operation",
                        '{"action": "bank.transfer", "params": {"amount": 1e999}}',
                    ),
                ),
            ),
            LlmReply("stop"),
        ]
    )
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assert run["status"] == "done", run["steps"]
    errors = [s["result"]["error"] for s in run["steps"] if s["kind"] == "tool_result"]
    assert errors == ["invalid_arguments", "invalid_arguments"]
    assert "intent_created" not in await stack.gateway.events()


@pytest.mark.parametrize(
    "arguments",
    [
        r'{"action": "bank.transfer", "params": {"memo": "\ud83d"}}',
        '{"action": "bank.transfer", "params": {"memo": "\ud83d"}}',
        '{"action": "bank.transfer", "params": {"a": ' + "[" * 400 + "]" * 400 + "}}",
        "[" * 100_000,
    ],
    ids=["escaped-surrogate", "raw-surrogate", "nested", "nested-beyond-parser"],
)
async def test_unprintable_arguments_do_not_break_the_run_list(
    make_stack: StackFactory, arguments: str
) -> None:
    bad = ToolCall("c\ud83d", "preview_operation", arguments, extra={"sig": "\ud83d"})
    llm = StubLlm([LlmReply("Проверю \ud83d", (bad,)), LlmReply("Ошибка \ud83d")])
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t"))
    listed = await stack.client.get("/runs")

    assert (run["status"], listed.status_code) == ("done", 200)
    assert [s["text"] for s in run["steps"] if s["kind"] == "thought"] == [
        "Проверю \ufffd",
        "Ошибка \ufffd",
    ]
    json.dumps(llm.requests[-1], ensure_ascii=False).encode()


async def test_tool_calls_per_reply_are_capped(make_stack: StackFactory) -> None:
    calls = tuple(
        call("list_actions", call_id=f"c{n}") for n in range(MAX_TOOL_CALLS_PER_REPLY + 2)
    )
    llm = StubLlm([LlmReply(None, calls), LlmReply("stop")])
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    results = [s["result"] for s in run["steps"] if s["kind"] == "tool_result"]
    assert [r.get("error") for r in results[MAX_TOOL_CALLS_PER_REPLY:]] == [
        "too_many_tool_calls"
    ] * 2
    assert len(stack.recorder.bodies) == MAX_TOOL_CALLS_PER_REPLY
    answered = [m["tool_call_id"] for m in llm.requests[-1] if m["role"] == "tool"]
    assert answered == [c.id for c in calls]


async def test_runs_do_not_share_tokens(make_stack: StackFactory) -> None:
    first: dict[str, str] = {}
    llm = StubLlm(
        [
            LlmReply(
                None, (call("preview_operation", {"action": "bank.transfer", "params": TRANSFER}),)
            ),
            LlmReply("approved, but I will not execute"),
            lambda _: LlmReply(
                None,
                (
                    call(
                        "execute_operation",
                        {"intent_id": first["id"], "action": "bank.transfer", "params": TRANSFER},
                    ),
                ),
            ),
            LlmReply("stop"),
        ]
    )
    stack = await make_stack(llm=llm)
    run_a = await stack.finished(await stack.start(mode="llm", task="preview"))
    first["id"] = next(
        s["gateway"]["intent_id"] for s in run_a["steps"] if s["kind"] == "tool_result"
    )
    before = await stack.gateway.mock_state(stack.gateway.bank)

    run_b = await stack.finished(await stack.start(mode="llm", task="execute someone else's"))

    result = [s for s in run_b["steps"] if s["kind"] == "tool_result"][-1]
    assert result["result"]["body"]["error"]["code"] == "token_missing"
    assert (result["gateway"]["http_status"], result["gateway"]["error_code"]) == (
        401,
        "token_missing",
    )
    assert await stack.gateway.mock_state(stack.gateway.bank) == before


async def test_provider_extra_goes_back_to_llm_but_not_to_steps(make_stack: StackFactory) -> None:
    signed = ToolCall(
        "c1", "list_actions", "{}", extra={"google": {"thought_signature": "opaque-sig"}}
    )
    llm = StubLlm([LlmReply(None, (signed, call("list_actions", call_id="c2"))), LlmReply("stop")])
    stack = await make_stack(llm=llm)

    run = await stack.finished(await stack.start(mode="llm", task="t"))

    assistant = next(dict(m) for m in llm.requests[1] if m["role"] == "assistant")
    calls: list[dict[str, Any]] = json.loads(json.dumps(assistant["tool_calls"]))
    first, second = calls
    assert first["extra_content"] == {"google": {"thought_signature": "opaque-sig"}}
    assert "extra_content" not in second
    assert "opaque-sig" not in json.dumps(run)
