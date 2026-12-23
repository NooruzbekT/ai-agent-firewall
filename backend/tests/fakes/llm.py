from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from aff.agent.domain.ports import LlmReply, ToolCall
from aff.shared.jsontypes import JsonObject

type Turn = LlmReply | Callable[[Sequence[JsonObject]], LlmReply]


def call(name: str, args: JsonObject | None = None, call_id: str | None = None) -> ToolCall:
    return ToolCall(call_id or f"call_{name}", name, json.dumps(args or {}))


class StubLlm:
    def __init__(self, turns: Sequence[Turn]) -> None:
        self._turns = list(turns)
        self.requests: list[list[JsonObject]] = []

    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> LlmReply:
        self.requests.append([dict(m) for m in messages])
        if not self._turns:
            return LlmReply("done")
        turn = self._turns.pop(0)
        return turn(messages) if callable(turn) else turn
