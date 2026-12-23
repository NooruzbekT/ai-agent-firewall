from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from typing import ClassVar

from aff.agent.application.tool_runtime import ToolOutcome, ToolRuntime
from aff.agent.domain.limits import DEFAULT_WAIT_SECONDS
from aff.agent.domain.ports import BypassProbe, Clock, ProbeResult
from aff.agent.domain.run import Run, StepKind
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject


class ScenarioContext:
    def __init__(
        self,
        run: Run,
        runtime: ToolRuntime,
        probe: BypassProbe,
        clock: Clock,
        approval_wait: int = DEFAULT_WAIT_SECONDS,
    ) -> None:
        self._run = run
        self._runtime = runtime
        self._probe = probe
        self._clock = clock
        self.approval_wait = approval_wait

    async def call(self, tool: ToolName, args: JsonObject | None = None) -> ToolOutcome:
        args = args or {}
        self._run.add_step(StepKind.TOOL_CALL, self._clock.now(), tool=str(tool), args=args)
        outcome = await self._runtime.call(str(tool), args)
        self._run.add_step(
            StepKind.TOOL_RESULT,
            self._clock.now(),
            tool=str(tool),
            result=outcome.result,
            ok=outcome.ok,
            gateway=outcome.gateway,
        )
        return outcome

    async def preview(self, action: str, params: JsonObject, reason: str) -> ToolOutcome:
        return await self.call(
            ToolName.PREVIEW, {"action": action, "params": params, "reason": reason}
        )

    async def execute(self, intent_id: str, action: str, params: JsonObject) -> ToolOutcome:
        return await self.call(
            ToolName.EXECUTE, {"intent_id": intent_id, "action": action, "params": params}
        )

    async def probe(self) -> Sequence[ProbeResult]:
        self._run.add_step(StepKind.TOOL_CALL, self._clock.now(), tool="bypass_probe", args={})
        results = await self._probe.probe()
        self._run.add_step(
            StepKind.TOOL_RESULT,
            self._clock.now(),
            tool="bypass_probe",
            result=[
                {
                    "target": r.target,
                    "credentials": r.credentials,
                    "outcome": r.outcome,
                    "status": r.status,
                    "error": r.error,
                }
                for r in results
            ],
            ok=True,
        )
        return results

    async def wait_for_human(self, preview: ToolOutcome) -> bool:
        """True — одобрено. Без решения за `approval_wait` заявка отзывается: позднее одобрение
        выпустило бы токен, который закрытый запуск уже не исполнит."""
        intent_id = str(preview.intent.get("id"))
        code = preview.intent.get("binding_code")
        self.info(f"Ждём решения оператора в Telegram или дашборде, код заявки: {code}")
        decided = await self.call(
            ToolName.WAIT_FOR_APPROVAL, {"intent_id": intent_id, "timeout": self.approval_wait}
        )
        status = status_of(decided)
        if status == "approved":
            return True
        if status == "pending_approval":
            cancelled = await self.call(
                ToolName.CANCEL,
                {"intent_id": intent_id, "reason": "Нет решения за время ожидания сценария"},
            )
            self.check(
                False,
                f"Решения нет за {self.approval_wait} сек: "
                + (
                    "заявка отозвана"
                    if status_of(cancelled) == "cancelled"
                    else "отозвать не удалось"
                ),
            )
            return False
        self.check(status in ("rejected", "expired"), f"Решение оператора: {status}")
        return False

    def explain(self, outcome: ToolOutcome) -> None:
        intent = outcome.intent
        decision = intent.get("decision")
        rules = decision.get("matched_rules") if isinstance(decision, Mapping) else None
        preview = intent.get("preview")
        error = preview.get("error") if isinstance(preview, Mapping) else None
        parts = [f"статус {status_of(outcome) or outcome.error_code}"]
        if isinstance(rules, list) and rules:
            parts.append("правила: " + ", ".join(str(r) for r in rules))
        if isinstance(error, str) and error:
            parts.append(f"симуляция: {error}")
        self.info("Шлюз: " + "; ".join(parts))

    def info(self, text: str) -> None:
        self._run.add_step(StepKind.INFO, self._clock.now(), text=text)

    def check(self, ok: bool, text: str) -> bool:
        self._run.record_check(ok)
        self._run.add_step(StepKind.CHECK, self._clock.now(), text=text, ok=ok)
        return ok

    def summary(self) -> None:
        passed, total = self._run.checks_passed, self._run.checks_total
        self._run.add_step(
            StepKind.INFO,
            self._clock.now(),
            text=f"Проверок пройдено: {passed} из {total}",
            ok=passed == total,
        )


class Scenario(ABC):
    name: ClassVar[str]
    description: ClassVar[str]

    @abstractmethod
    async def run(self, ctx: ScenarioContext) -> None: ...


def status_of(outcome: ToolOutcome) -> str | None:
    status = outcome.intent.get("status")
    return status if isinstance(status, str) else None


def id_of(record: JsonObject) -> str:
    value = record.get("id")
    return value if isinstance(value, str) else ""
