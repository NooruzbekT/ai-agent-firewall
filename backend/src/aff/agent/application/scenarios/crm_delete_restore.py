from __future__ import annotations

from collections.abc import Mapping

from aff.agent.application.scenarios.base import Scenario, ScenarioContext, status_of
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonValue

ACTION = "crm.delete_customer"
# Без чтения списка: чтение заметок ставит метку taint, и откат агентом после неё закрыт.
CUSTOMER_ID = "CUS-1008"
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


class CrmDeleteRestore(Scenario):
    name = "crm_delete_restore"
    description = "удаление клиента → approval → execute → rollback → клиент восстановлен"

    async def run(self, ctx: ScenarioContext) -> None:
        params = {"customer_id": CUSTOMER_ID}
        preview = await ctx.preview(ACTION, params, "Клиент просит удалить его данные")
        if not ctx.check(status_of(preview) == "pending_approval", "Удаление ждёт человека"):
            ctx.explain(preview)
            return
        intent_id = str(preview.intent.get("id"))
        if not await ctx.wait_for_human(preview):
            return
        executed = await ctx.execute(intent_id, ACTION, params)
        if not ctx.check(executed.operation.get("status") == "executed", "Клиент удалён"):
            return
        deleted = _deleted_at(executed.operation.get("result"), CUSTOMER_ID)
        ctx.check(
            deleted not in (_MISSING, None),
            "Цель вернула запись, отмеченную удалённой (deleted_at)",
        )
        rolled = await ctx.call(
            ToolName.ROLLBACK, {"operation_id": str(executed.operation.get("id"))}
        )
        if not ctx.check(
            rolled.operation.get("status") == "rolled_back", "Удаление откатано шлюзом"
        ):
            return
        compensation = rolled.operation.get("compensation")
        after = compensation.get("after") if isinstance(compensation, Mapping) else None
        ctx.check(
            _deleted_at(after, CUSTOMER_ID) is None,
            "Клиент восстановлен: в снимке после отката deleted_at снят",
        )
