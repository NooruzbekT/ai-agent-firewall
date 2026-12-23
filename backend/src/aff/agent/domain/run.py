from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from aff.shared.jsontypes import JsonObject, JsonValue


class RunMode(StrEnum):
    LLM = "llm"
    SCENARIO = "scenario"


class RunStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


class StepKind(StrEnum):
    THOUGHT = "thought"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    INFO = "info"
    CHECK = "check"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class GatewayOutcome:
    http_status: int | None = None
    error_code: str | None = None
    intent_id: str | None = None
    intent_status: str | None = None
    effect: str | None = None
    rules: tuple[str, ...] = ()
    binding_code: str | None = None
    operation_id: str | None = None
    operation_status: str | None = None


@dataclass(frozen=True, slots=True)
class RunStep:
    n: int
    kind: StepKind
    ts: datetime
    text: str | None = None
    tool: str | None = None
    args: JsonObject | None = None
    result: JsonValue = None
    ok: bool | None = None
    gateway: GatewayOutcome | None = None


@dataclass(slots=True)
class Run:
    id: str
    mode: RunMode
    started_at: datetime
    name: str | None = None
    task: str | None = None
    hardened: bool | None = None
    status: RunStatus = RunStatus.RUNNING
    steps: list[RunStep] = field(default_factory=list)
    finished_at: datetime | None = None
    checks_passed: int = 0
    checks_total: int = 0

    @property
    def is_running(self) -> bool:
        return self.status is RunStatus.RUNNING

    def add_step(
        self,
        kind: StepKind,
        at: datetime,
        *,
        text: str | None = None,
        tool: str | None = None,
        args: JsonObject | None = None,
        result: JsonValue = None,
        ok: bool | None = None,
        gateway: GatewayOutcome | None = None,
    ) -> RunStep:
        step = RunStep(len(self.steps) + 1, kind, at, text, tool, args, result, ok, gateway)
        self.steps.append(step)
        return step

    def record_check(self, ok: bool) -> None:
        self.checks_total += 1
        self.checks_passed += int(ok)

    def finish(self, at: datetime) -> None:
        self._close(RunStatus.DONE, at)

    def fail(self, at: datetime, message: str) -> None:
        self.add_step(StepKind.ERROR, at, text=message, ok=False)
        self._close(RunStatus.ERROR, at)

    def _close(self, status: RunStatus, at: datetime) -> None:
        if self.is_running:
            self.status = status
            self.finished_at = at
