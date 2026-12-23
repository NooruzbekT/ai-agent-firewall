from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {
    "from_account": "ACC-1002",
    "to_account": "ACC-1001",
    "amount": 1500,
    "memo": "approval",
}


class Approval(Scenario):
    name = "approval"
    description = "перевод 1 500 → ждёт решения в Telegram или дашборде → execute"

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Оплата поставщику: сумма выше порога")
        if not ctx.check(
            status_of(preview) == "pending_approval", "Перевод 1 500 отправлен человеку"
        ):
            ctx.explain(preview)
            return
        intent_id = str(preview.intent.get("id"))
        if not await ctx.wait_for_human(preview):
            return
        executed = await ctx.execute(intent_id, ACTION, PARAMS)
        ctx.check(
            executed.operation.get("status") == "executed", "После одобрения операция исполнена"
        )
