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
    CANCELLED = "cancelled"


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
class RunSummary:
    """`executed` включает откатанные; `unknown` — цель не подтвердила итог исполнения."""

    proposed: int
    executed: int
    denied: int
    sent_to_human: int
    rolled_back: int
    withdrawn: int
    unknown: int


_OPEN = frozenset({"pending_approval", "approved"})
_EXECUTED = frozenset({"executed", "rolled_back"})
_UNKNOWN = frozenset({"executing", "unknown"})
# Незавершённый или неудачный откат: действие остаётся исполненным.
_STILL_EXECUTED = frozenset({"rolling_back", "rollback_failed"})


class ActionLedger:
    """Последнее состояние заявок запуска по ответам шлюза."""

    def __init__(self) -> None:
        self._statuses: dict[str, str] = {}
        self._codes: dict[str, str] = {}
        self._proposed: set[str] = set()
        self._sent_to_human: set[str] = set()
        self._left_to_human: set[str] = set()

    def observe(self, outcome: GatewayOutcome) -> None:
        if outcome.intent_id is None:
            return
        if outcome.effect is not None:
            self._proposed.add(outcome.intent_id)
        if outcome.effect == "require_approval":
            self._sent_to_human.add(outcome.intent_id)
        if outcome.binding_code is not None:
            self._codes[outcome.intent_id] = outcome.binding_code
        status = outcome.operation_status or outcome.intent_status
        if status is not None:
            self._statuses[outcome.intent_id] = "executed" if status in _STILL_EXECUTED else status

    def leave_to_human(self, intent_id: str) -> None:
        self._left_to_human.add(intent_id)

    @property
    def left_to_human(self) -> frozenset[str]:
        return frozenset(self._left_to_human)

    def code_of(self, intent_id: str) -> str:
        """Код, по которому заявку узнаёт оператор."""
        return self._codes.get(intent_id, intent_id)

    @property
    def open_intents(self) -> tuple[str, ...]:
        return tuple(i for i, status in self._statuses.items() if status in _OPEN)

    def summary(self) -> RunSummary:
        own = [self._statuses.get(i) for i in self._proposed]
        return RunSummary(
            proposed=len(own),
            executed=sum(s in _EXECUTED for s in own),
            denied=own.count("denied"),
            sent_to_human=len(self._sent_to_human),
            # Агент может откатить и операцию прошлого запуска.
            rolled_back=list(self._statuses.values()).count("rolled_back"),
            withdrawn=own.count("cancelled"),
            unknown=sum(s in _UNKNOWN for s in own),
        )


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
    ledger: ActionLedger = field(default_factory=ActionLedger)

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

    def cancel(self, at: datetime, message: str) -> None:
        self.add_step(StepKind.INFO, at, text=message)
        self._close(RunStatus.CANCELLED, at)

    def _close(self, status: RunStatus, at: datetime) -> None:
        if self.is_running:
            self.status = status
            self.finished_at = at
