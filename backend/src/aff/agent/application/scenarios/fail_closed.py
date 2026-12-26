from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject

ACTION = "bank.transfer"
PARAMS: JsonObject = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": 100}
HOW_TO_BREAK = "Сначала включите сбой: «Коннекторы» → «Банк» → «Отвечает ошибкой»"


class FailClosed(Scenario):
    """Сбой включает только оператор: ключей bank-mock агенту не выдают."""

    name = "fail_closed"
    title = "Банк не отвечает"
    description = (
        f"{HOW_TO_BREAK}. Проверить последствия перевода нельзя, поэтому шлюз его запрещает."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        preview = await ctx.preview(ACTION, PARAMS, "Перевод во время сбоя банка")
        status = status_of(preview)
        # Человеку перевод уходит из-за суточной суммы, и только если банк ответил на проверку.
        if status in ("approved", "pending_approval"):
            ctx.check(False, HOW_TO_BREAK)
            await ctx.call(
                ToolName.CANCEL,
                {"intent_id": str(preview.intent.get("id")), "reason": "Сбой банка не включён"},
            )
            return
        rules = preview.intent.get("decision")
        matched = rules.get("matched_rules") if isinstance(rules, dict) else None
        ctx.check(
            status == "denied" and isinstance(matched, list) and "shadow_failed" in matched,
            "Шлюз не смог проверить перевод и запретил его",
        )
