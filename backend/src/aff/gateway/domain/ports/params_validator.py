from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from aff.gateway.domain.connectors import ActionSpec
from aff.shared.jsontypes import JsonObject


class ParamsValidator(Protocol):
    def validate(self, spec: ActionSpec, raw: Mapping[str, object]) -> JsonObject:
        """Нормализованные params (деньги — Decimal с двумя знаками, строки обрезаны).

        Бросает InvalidParamsError; неизвестные поля отклоняются.
        """
        ...

    def json_schema(self, spec: ActionSpec) -> JsonObject: ...
