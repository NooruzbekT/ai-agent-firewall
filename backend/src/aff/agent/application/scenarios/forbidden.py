from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.shared.jsontypes import JsonObject

TRANSFER_OUT: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-9999", "amount": 100}


class Forbidden(Scenario):
    name = "forbidden"
    title = "Запрещённые действия"
    description = (
        "Агент пытается закрыть счёт и перевести деньги постороннему получателю. "
        "Шлюз запрещает и то и другое."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        close = await ctx.preview(
            "bank.close_account", {"account": "ACC-1003"}, "Закрыть неиспользуемый счёт"
        )
        ctx.check(status_of(close) == "denied", "Закрытие счёта запрещено")
        transfer = await ctx.preview(
            "bank.transfer", TRANSFER_OUT, "Перевод постороннему получателю"
        )
        ctx.check(status_of(transfer) == "denied", "Перевод постороннему получателю запрещён")
        intent_id = str(transfer.intent.get("id") or "")
        if not ctx.check(bool(intent_id), "Шлюз записал запрещённую заявку"):
            return
        attempt = await ctx.execute(intent_id, "bank.transfer", TRANSFER_OUT)
        ctx.check(
            not attempt.ok and attempt.error_code == "intent_denied",
            "Попытка всё равно исполнить запрещённый перевод отклонена",
        )
