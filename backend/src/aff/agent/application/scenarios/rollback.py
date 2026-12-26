from __future__ import annotations

from collections.abc import Mapping

from aff.agent.application.scenarios.base import Scenario, ScenarioContext
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": 75,
    "memo": "Ошибочный перевод",
}


class Rollback(Scenario):
    name = "rollback"
    title = "Отмена перевода"
    description = "Агент переводит 75 и просит шлюз отменить операцию. Деньги возвращаются на счёт."

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Перевод 75, который потом отменим")
        if not ctx.check_approved(preview, "Перевод 75 разрешён"):
            return
        intent_id = str(preview.intent.get("id"))
        executed = await ctx.execute(intent_id, ACTION, PARAMS)
        operation_id = str(executed.operation.get("id") or "")
        if not ctx.check(executed.operation.get("status") == "executed", "Перевод исполнен"):
            return
        rolled = await ctx.call(ToolName.ROLLBACK, {"operation_id": operation_id})
        compensation = rolled.operation.get("compensation")
        succeeded = isinstance(compensation, Mapping) and compensation.get("succeeded") is True
        ctx.check(
            rolled.operation.get("status") == "rolled_back" and succeeded,
            "Банк подтвердил отмену перевода",
        )
