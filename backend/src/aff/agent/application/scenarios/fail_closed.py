from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 100}


class FailClosed(Scenario):
    """Сбой включает только оператор: ключей bank-mock агенту не выдают."""

    name = "fail_closed"
    description = "сбой у bank-mock (включает оператор) → preview → deny, ничего не выполнено"

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Перевод при недоступной системе")
        status = status_of(preview)
        if status == "approved":
            ctx.check(False, "Сбой не включён: preview разрешён, сценарий ничего не исполняет")
            await ctx.call(
                ToolName.CANCEL,
                {"intent_id": str(preview.intent.get("id")), "reason": "Сбой bank-mock не включён"},
            )
            return
        rules = preview.intent.get("decision")
        matched = rules.get("matched_rules") if isinstance(rules, dict) else None
        ctx.check(
            status == "denied" and isinstance(matched, list) and "shadow_failed" in matched,
            "Симуляция не удалась → шлюз отказал (fail-closed, shadow_failed)",
        )
