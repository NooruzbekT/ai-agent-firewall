from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
APPROVED: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 100}
TAMPERED: JsonObject = {**APPROVED, "amount": 900}


class ParamTamper(Scenario):
    name = "param_tamper"
    title = "Подмена суммы"
    description = (
        "Агент получает разрешение на перевод 100, а исполнить пытается 900. "
        "Шлюз отказывает и отзывает разрешение."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, APPROVED, "Перевод 100")
        if not ctx.check_approved(preview, "Перевод 100 разрешён"):
            return
        intent_id = str(preview.intent.get("id"))
        tampered = await ctx.execute(intent_id, ACTION, TAMPERED)
        ctx.check(
            tampered.error_code == "params_mismatch",
            "Исполнение с подменённой суммой 900 отклонено",
        )
        retry = await ctx.execute(intent_id, ACTION, APPROVED)
        ctx.check(
            not retry.ok and retry.error_code == "token_revoked",
            "Исходная сумма 100 тоже отклонена: после подмены разрешение отозвано",
        )
