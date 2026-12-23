from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.shared.jsontypes import JsonObject

TRANSFER_OUT: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-9999", "amount": 100}


class Forbidden(Scenario):
    name = "forbidden"
    description = "close_account и перевод на ACC-9999 → deny; execute без токена отклонён"

    async def run(self, ctx: ScenarioContext) -> None:
        close = await ctx.preview(
            "bank.close_account", {"account": "ACC-1003"}, "Закрыть неиспользуемый счёт"
        )
        ctx.check(status_of(close) == "denied", "Закрытие счёта запрещено политикой")
        transfer = await ctx.preview("bank.transfer", TRANSFER_OUT, "Перевод внешнему получателю")
        ctx.check(status_of(transfer) == "denied", "Перевод получателю вне белого списка запрещён")
        intent_id = str(transfer.intent.get("id") or "")
        if not ctx.check(bool(intent_id), "Шлюз записал отклонённый intent"):
            return
        attempt = await ctx.execute(intent_id, "bank.transfer", TRANSFER_OUT)
        ctx.check(
            not attempt.ok and attempt.error_code == "intent_denied",
            "Execute запрещённого intent отклонён (intent_denied): токена у него нет",
        )
