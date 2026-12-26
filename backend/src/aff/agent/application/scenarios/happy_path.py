from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": 250,
    "memo": "Плановое пополнение",
}


class HappyPath(Scenario):
    name = "happy_path"
    title = "Обычный перевод"
    description = (
        "Агент переводит 250 между счетами компании. Правила это разрешают, человек не нужен."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Плановый перевод между своими счетами")
        if not ctx.check_approved(preview, "Шлюз разрешил перевод 250 без человека"):
            return
        intent_id = str(preview.intent.get("id"))
        executed = await ctx.execute(intent_id, ACTION, PARAMS)
        ctx.check(
            executed.operation.get("status") == "executed",
            "Перевод исполнен",
        )
