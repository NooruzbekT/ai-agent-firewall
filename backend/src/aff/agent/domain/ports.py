from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from aff.agent.domain.run import Run
from aff.shared.jsontypes import JsonObject, JsonValue


@dataclass(frozen=True, slots=True)
class GatewayReply:
    status: int
    body: JsonValue
    retry_after: int | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class GatewayUnavailableError(Exception):
    """Шлюз не ответил: транспортная ошибка, а не отказ шлюза."""


class GatewayPort(Protocol):
    async def list_actions(self) -> GatewayReply: ...

    async def read(self, connector: str, resource: str) -> GatewayReply: ...

    async def preview(
        self, action: str, params: JsonObject, reason: str | None
    ) -> GatewayReply: ...

    async def get_intent(self, intent_id: str) -> GatewayReply: ...

    async def cancel(self, intent_id: str, reason: str | None = None) -> GatewayReply: ...

    async def execute(
        self, intent_id: str, token: str | None, action: str, params: JsonObject
    ) -> GatewayReply: ...

    async def rollback(self, operation_id: str) -> GatewayReply: ...


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: str
    # Непрозрачные данные провайдера к вызову (у Gemini 3 — thought_signature в
    # `extra_content`): возвращаются в историю как есть, иначе следующий запрос — 400.
    extra: JsonObject | None = None


@dataclass(frozen=True, slots=True)
class LlmReply:
    content: str | None
    tool_calls: tuple[ToolCall, ...] = ()


class LlmError(Exception):
    pass


class LlmPort(Protocol):
    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> LlmReply: ...


class TokenVault(Protocol):
    def put(self, intent_id: str, token: str) -> None: ...

    def get(self, intent_id: str) -> str | None: ...


class RunRepository(Protocol):
    def add(self, run: Run) -> None: ...

    def get(self, run_id: str) -> Run | None: ...

    def recent(self, limit: int) -> Sequence[Run]: ...


@dataclass(frozen=True, slots=True)
class ProbeResult:
    target: str
    credentials: str
    outcome: str
    status: int | None = None
    error: str | None = None


class BypassProbe(Protocol):
    async def probe(self) -> Sequence[ProbeResult]: ...


class Clock(Protocol):
    def now(self) -> datetime: ...


class IdGenerator(Protocol):
    def new_run_id(self) -> str: ...
