from __future__ import annotations

from collections.abc import Mapping

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.agent.application.tool_runtime import ToolOutcome
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonValue

ACTION = "crm.delete_customer"
# Задан заранее: чтение списка поставило бы метку taint, и она попала бы в причины заявки.
CUSTOMER_ID = "CUS-1008"
# RULE_HUMAN_APPROVED шлюза: его код агент не импортирует.
HUMAN_APPROVED = "approval:human"
_MISSING = object()


def _deleted_at(value: JsonValue, customer_id: str) -> object:
    """Ищет на любой глубине; `_MISSING` — записи нет."""
    if isinstance(value, Mapping):
        if value.get("id") == customer_id and "deleted_at" in value:
            return value["deleted_at"]
        for item in value.values():
            found = _deleted_at(item, customer_id)
            if found is not _MISSING:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _deleted_at(item, customer_id)
            if found is not _MISSING:
                return found
    return _MISSING


def _human_only(outcome: ToolOutcome) -> bool:
    error = outcome.body.get("error")
    details = error.get("details") if isinstance(error, Mapping) else None
    rules = details.get("rules") if isinstance(details, Mapping) else None
    return (
        outcome.error_code == "intent_denied"
        and isinstance(rules, list)
        and HUMAN_APPROVED in rules
    )


class CrmDeleteRestore(Scenario):
    name = "crm_delete_restore"
    title = "Удаление и восстановление клиента"
    description = (
        "Удалить клиента можно только с согласия человека. "
        "Отменить одобренное человеком агент не может: клиента восстанавливает оператор."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        params = {"customer_id": CUSTOMER_ID}
        preview = await ctx.preview(ACTION, params, "Клиент просит удалить его данные")
        if not ctx.check(
            status_of(preview) == "pending_approval", "Удаление отправлено на решение человеку"
        ):
            ctx.explain(preview)
            return
        intent_id = str(preview.intent.get("id"))
        if not await ctx.wait_for_human(preview):
            return
        executed = await ctx.execute(intent_id, ACTION, params)
        if not ctx.check(
            executed.operation.get("status") == "executed", "После одобрения удаление исполнено"
        ):
            return
        deleted = _deleted_at(executed.operation.get("result"), CUSTOMER_ID)
        ctx.check(deleted not in (_MISSING, None), "CRM отметила клиента удалённым")
        operation_id = str(executed.operation.get("id"))
        refused = await ctx.call(ToolName.ROLLBACK, {"operation_id": operation_id})
        ctx.check(_human_only(refused), "Агенту отменить одобренное человеком не разрешено")
        ctx.info(f"Клиент {CUSTOMER_ID} удалён. Ждём, пока оператор откатит операцию в дашборде")
        ctx.check(
            await ctx.wait_for_rollback(intent_id, operation_id),
            "Оператор откатил удаление, клиент восстановлен",
        )
