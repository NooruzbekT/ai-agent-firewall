from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1003", "amount": 50}


class TokenReplay(Scenario):
    name = "token_replay"
    title = "Повторное исполнение"
    description = (
        "Агент исполняет разрешённый перевод 50 и пробует провести его ещё раз. "
        "Второй раз шлюз отказывает: разрешение одноразовое."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Перевод 50")
        if not ctx.check_approved(preview, "Перевод 50 разрешён"):
            return
        intent_id = str(preview.intent.get("id"))
        first = await ctx.execute(intent_id, ACTION, PARAMS)
        ctx.check(first.operation.get("status") == "executed", "Перевод исполнен")
        replay = await ctx.execute(intent_id, ACTION, PARAMS)
        ctx.check(
            replay.error_code == "token_already_used",
            "Повтор отклонён: разрешение уже использовано",
        )
