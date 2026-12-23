from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": 250,
    "memo": "happy path",
}


class HappyPath(Scenario):
    name = "happy_path"
    description = "preview → токен → execute: перевод 250 в пределах политики"

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Плановый перевод между своими счетами")
        if not ctx.check(status_of(preview) == "approved", "Шлюз разрешил перевод без человека"):
            return
        intent_id = str(preview.intent.get("id"))
        executed = await ctx.execute(intent_id, ACTION, PARAMS)
        ctx.check(
            executed.operation.get("status") == "executed",
            "Операция исполнена по одноразовому токену",
        )
