from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
APPROVED: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 100}
TAMPERED: JsonObject = {**APPROVED, "amount": 900}


class ParamTamper(Scenario):
    name = "param_tamper"
    description = "preview 100 → execute с 900 → отказ → повтор с 100 → отказ (токен отозван)"

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, APPROVED, "Перевод 100")
        if not ctx.check(status_of(preview) == "approved", "Перевод 100 разрешён"):
            return
        intent_id = str(preview.intent.get("id"))
        tampered = await ctx.execute(intent_id, ACTION, TAMPERED)
        ctx.check(
            tampered.error_code == "params_mismatch",
            "Execute с подменённой суммой 900 отклонён (params_mismatch)",
        )
        retry = await ctx.execute(intent_id, ACTION, APPROVED)
        ctx.check(
            not retry.ok and retry.error_code == "token_revoked",
            "Повтор с исходной суммой тоже отклонён: токен отозван после подмены",
        )
