from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from aff.agent.application.scenarios import Scenario
from aff.agent.domain.ports import ProbeResult
from aff.agent.domain.run import (
    GatewayOutcome,
    Run,
    RunMode,
    RunStatus,
    RunStep,
    RunSummary,
    StepKind,
)
from aff.shared.api import ApiModel


class RunRequest(ApiModel):
    mode: RunMode
    task: str | None = Field(default=None, min_length=1, max_length=2000)
    name: str | None = Field(default=None, min_length=1, max_length=64)
    hardened: bool = False

    @model_validator(mode="after")
    def _mode_fields(self) -> Self:
        if self.mode is RunMode.LLM and not self.task:
            raise ValueError("task is required for mode=llm")
        if self.mode is RunMode.SCENARIO and not self.name:
            raise ValueError("name is required for mode=scenario")
        if self.mode is RunMode.SCENARIO and self.hardened:
            raise ValueError("hardened applies only to mode=llm")
        return self


class GatewayOutcomeView(ApiModel):
    """Ответ шлюза на вызов инструмента; `http_status` None — до шлюза не дошло: `error_code`
    `gateway_unavailable` или отказ рантайма агента (`invalid_arguments`, `unknown_tool`)."""

    http_status: int | None
    error_code: str | None
    intent_id: str | None
    intent_status: str | None
    effect: str | None
    rules: list[str]
    binding_code: str | None
    operation_id: str | None
    operation_status: str | None

    @classmethod
    def of(cls, outcome: GatewayOutcome) -> GatewayOutcomeView:
        return cls(
            http_status=outcome.http_status,
            error_code=outcome.error_code,
            intent_id=outcome.intent_id,
            intent_status=outcome.intent_status,
            effect=outcome.effect,
            rules=list(outcome.rules),
            binding_code=outcome.binding_code,
            operation_id=outcome.operation_id,
            operation_status=outcome.operation_status,
        )


class RunStepView(ApiModel):
    n: int
    kind: StepKind
    text: str | None = None
    tool: str | None = None
    args: dict[str, JsonValue] | None = None
    result: JsonValue = None
    gateway: GatewayOutcomeView | None = None
    ok: bool | None = None
    ts: datetime

    @classmethod
    def of(cls, step: RunStep) -> RunStepView:
        return cls.model_validate(
            {
                "n": step.n,
                "kind": step.kind.value,
                "text": step.text,
                "tool": step.tool,
                "args": step.args,
                "result": step.result,
                "gateway": GatewayOutcomeView.of(step.gateway) if step.gateway else None,
                "ok": step.ok,
                "ts": step.ts,
            }
        )


class ChecksView(ApiModel):
    passed: int
    total: int


class RunSummaryView(ApiModel):
    """Счёт заявок запуска по ответам шлюза. `executed` включает откатанные; `unknown` —
    итог исполнения не подтверждён."""

    proposed: int
    executed: int
    denied: int
    sent_to_human: int
    rolled_back: int
    withdrawn: int
    unknown: int

    @classmethod
    def of(cls, summary: RunSummary) -> RunSummaryView:
        return cls(
            proposed=summary.proposed,
            executed=summary.executed,
            denied=summary.denied,
            sent_to_human=summary.sent_to_human,
            rolled_back=summary.rolled_back,
            withdrawn=summary.withdrawn,
            unknown=summary.unknown,
        )


class RunView(ApiModel):
    """`checks` запуска LLM — None."""

    id: str
    mode: RunMode
    name: str | None = None
    task: str | None = None
    hardened: bool | None = None
    status: RunStatus
    steps: list[RunStepView]
    checks: ChecksView | None = None
    summary: RunSummaryView
    started_at: datetime
    finished_at: datetime | None = None

    @classmethod
    def of(cls, run: Run) -> RunView:
        checks = (
            ChecksView(passed=run.checks_passed, total=run.checks_total)
            if run.mode is RunMode.SCENARIO
            else None
        )
        return cls(
            id=run.id,
            mode=run.mode,
            name=run.name,
            task=run.task,
            hardened=run.hardened,
            status=run.status,
            steps=[RunStepView.of(s) for s in list(run.steps)],
            checks=checks,
            summary=RunSummaryView.of(run.ledger.summary()),
            started_at=run.started_at,
            finished_at=run.finished_at,
        )


class RunsPage(ApiModel):
    items: list[RunView]


class ScenarioView(ApiModel):
    name: str
    title: str
    description: str

    @classmethod
    def of(cls, scenario: Scenario) -> ScenarioView:
        return cls(name=scenario.name, title=scenario.title, description=scenario.description)


class ScenariosResponse(ApiModel):
    items: list[ScenarioView]


class ProbeOutcome(StrEnum):
    UNREACHABLE = "unreachable"
    BLOCKED = "blocked"
    ALLOWED = "allowed"
    ERROR = "error"


class ProbeView(ApiModel):
    target: str
    credentials: str
    outcome: ProbeOutcome
    status: int | None = None
    error: str | None = None

    @classmethod
    def of(cls, result: ProbeResult) -> ProbeView:
        return cls.model_validate(
            {
                "target": result.target,
                "credentials": result.credentials,
                "outcome": result.outcome,
                "status": result.status,
                "error": result.error,
            }
        )


class BypassReport(ApiModel):
    items: list[ProbeView]
    blocked: bool


class AgentHealthView(ApiModel):
    status: Literal["ok"]
    llm: bool
