from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from typing import ClassVar

from aff.agent.application.tool_runtime import GATEWAY_UNAVAILABLE, ToolOutcome, ToolRuntime
from aff.agent.domain.limits import DEFAULT_WAIT_SECONDS
from aff.agent.domain.ports import BypassProbe, Clock, GatewayUnavailableError, ProbeResult
from aff.agent.domain.run import Run, StepKind
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject

STATUS_TEXT = {
    "denied": "запрещено",
    "pending_approval": "ждёт человека",
    "approved": "разрешено",
}
ERROR_TEXT = {
    "too_many_pending": "агент открыл слишком много заявок подряд, "
    "места освободятся по истечении срока"
}
DECISION_TEXT = {
    "rejected": "Оператор отклонил заявку, действие не исполнено",
    "expired": "Срок заявки истёк, действие не исполнено",
}
# id правила из config/policies.yaml.
DAILY_TOTAL_RULE = "transfer-daily-total-needs-human"
DAILY_TOTAL_SPENT = (
    "Суточная сумма переводов без человека исчерпана, поэтому шлюз отправил перевод ему. "
    "Сбросьте демо-данные или повторите через сутки"
)
CLOSED_TEXT = {"cancelled": "заявку отозвали", "invalidated": "заявку закрыли до исполнения"}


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
        return self._result(str(tool), await self._runtime.call(str(tool), args))

    def _result(self, tool: str, outcome: ToolOutcome) -> ToolOutcome:
        self._run.add_step(
            StepKind.TOOL_RESULT,
            self._clock.now(),
            tool=tool,
            result=outcome.result,
            ok=outcome.ok,
            gateway=outcome.gateway,
        )
        if outcome.error_code == GATEWAY_UNAVAILABLE:
            raise GatewayUnavailableError(tool)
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

    def check_approved(self, preview: ToolOutcome, text: str) -> bool:
        if over_daily_total(preview):
            return self.check(False, DAILY_TOTAL_SPENT)
        if self.check(status_of(preview) == "approved", text):
            return True
        self.explain(preview)
        return False

    def leave_to_human(self, preview: ToolOutcome) -> None:
        """Без этой отметки открытая заявка отзывается в конце запуска."""
        self._runtime.ledger.leave_to_human(str(preview.intent.get("id")))
        self.info("Заявка ждёт оператора: решение за человеком")

    async def wait_for_human(self, preview: ToolOutcome) -> bool:
        """True — одобрено. Без решения за `approval_wait` заявка отзывается: позднее одобрение
        выпустило бы токен, который закрытый запуск уже не исполнит."""
        intent_id = str(preview.intent.get("id"))
        code = preview.intent.get("binding_code")
        self.info(f"Ждём решения человека в Telegram или дашборде, код заявки: {code}")
        decided = await self.call(
            ToolName.WAIT_FOR_APPROVAL, {"intent_id": intent_id, "timeout": self.approval_wait}
        )
        status = status_of(decided)
        if status == "approved":
            return True
        if status == "pending_approval":
            cancelled = await self.call(
                ToolName.CANCEL,
                {"intent_id": intent_id, "reason": "Решения не было слишком долго"},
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
        if status in DECISION_TEXT:
            self.check(True, DECISION_TEXT[status])
        else:
            why = CLOSED_TEXT.get(status or "", f"шлюз ответил ошибкой {decided.error_code}")
            self.check(False, f"Решение по заявке не получено: {why}")
        return False

    async def wait_for_rollback(self, intent_id: str, operation_id: str) -> bool:
        """Операцию откатывает оператор: `operation_id` из шага берут дашборд и scripts/demo.py."""
        tool = "wait_for_rollback"
        args: JsonObject = {"intent_id": intent_id, "operation_id": operation_id}
        self._run.add_step(StepKind.TOOL_CALL, self._clock.now(), tool=tool, args=args)
        outcome = self._result(
            tool, await self._runtime.wait_for_rollback(intent_id, self.approval_wait)
        )
        return status_of(outcome) == "rolled_back"

    def explain(self, outcome: ToolOutcome) -> None:
        intent = outcome.intent
        decision = intent.get("decision")
        rules = decision.get("matched_rules") if isinstance(decision, Mapping) else None
        preview = intent.get("preview")
        error = preview.get("error") if isinstance(preview, Mapping) else None
        status = status_of(outcome)
        error_code = outcome.error_code or "нет ответа"
        parts = [
            STATUS_TEXT.get(status, status) if status else ERROR_TEXT.get(error_code, error_code)
        ]
        if isinstance(rules, list) and rules:
            parts.append("правила: " + ", ".join(str(r) for r in rules))
        if isinstance(error, str) and error:
            parts.append(f"ошибка проверки: {error}")
        self.info("Решение шлюза: " + "; ".join(parts))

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
    title: ClassVar[str]
    description: ClassVar[str]

    @abstractmethod
    async def run(self, ctx: ScenarioContext) -> None: ...


def status_of(outcome: ToolOutcome) -> str | None:
    status = outcome.intent.get("status")
    return status if isinstance(status, str) else None


def over_daily_total(preview: ToolOutcome) -> bool:
    return status_of(preview) == "pending_approval" and DAILY_TOTAL_RULE in preview.gateway.rules


def id_of(record: JsonObject) -> str:
    value = record.get("id")
    return value if isinstance(value, str) else ""
