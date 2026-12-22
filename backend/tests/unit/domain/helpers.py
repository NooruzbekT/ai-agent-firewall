from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.shared.jsontypes import JsonObject

TRANSFER = ActionName("bank", "transfer")
TRANSFER_PARAMS: JsonObject = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": Decimal("250"),
}

type IntentFactory = Callable[..., Intent]
type OperationFactory = Callable[..., Operation]
