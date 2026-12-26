from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field, JsonValue

from aff.gateway.application.dto import IntentResult
from aff.gateway.domain.entities.intent import Intent, binding_code
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.services.redaction import redact_object, visible_diff
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import (
    ClosedReason,
    IntentStatus,
    OperationStatus,
    Reversibility,
    Simulation,
)
from aff.gateway.domain.value_objects.preview import VERSION_LENGTH
from aff.gateway.domain.value_objects.risk import RiskLevel
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.shared.api import ApiModel
from aff.shared.crypto import canonical_json
from aff.shared.text import visible_line

MAX_REASON = 2000
MAX_PARAM_KEYS = 64
# Кто из людей одобрил, агенту знать незачем: это идентификатор оператора.
AGENT_DECIDED_BY = "human"


def _canonicalizable(params: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Отклоняет то, что не представимо в хеше params (NaN, огромные экспоненты)."""
    try:
        canonical_json(params)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"params cannot be canonicalized: {exc}") from exc
    return params


Params = Annotated[
    dict[str, JsonValue], Field(max_length=MAX_PARAM_KEYS), AfterValidator(_canonicalizable)
]
# Обоснование видит человек, который решает: переводами строк агент нарисовал бы в карточке
# поддельные строки шлюза.
Reason = Annotated[str, Field(max_length=MAX_REASON), AfterValidator(visible_line)]


class PreviewRequest(ApiModel):
    model_config = ConfigDict(extra="forbid")
    action: Annotated[str, Field(min_length=1, max_length=129)]
    params: Params = Field(default_factory=dict)
    reason: Reason | None = None


class CancelRequest(ApiModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason | None = None


class ApproveRequest(ApiModel):
    model_config = ConfigDict(extra="forbid")
    preview_version: Annotated[
        str | None,
        Field(
            pattern=rf"^[0-9a-f]{{{VERSION_LENGTH}}}$",
            description="intent.preview.version, который видел оператор; другой — 409",
        ),
    ] = None


class ExecuteRequest(ApiModel):
    """Отсутствующий токен здесь допускается, чтобы дать `token_missing`, а не 422."""

    model_config = ConfigDict(extra="forbid")
    token: Annotated[str | None, Field(max_length=4096)] = None
    action: Annotated[str, Field(min_length=1, max_length=129)]
    params: Params = Field(default_factory=dict)


class DecisionView(ApiModel):
    effect: Effect
    matched_rules: list[str]
    reasons: list[str]


class DiffItemView(ApiModel):
    path: str
    before: JsonValue
    after: JsonValue


class EffectsView(ApiModel):
    before: dict[str, JsonValue]
    after: dict[str, JsonValue]
    diff: list[DiffItemView]


class PreviewView(ApiModel):
    simulation: Simulation
    reversibility: Reversibility
    would_succeed: bool
    effects: EffectsView
    error: str | None = None
    version: Annotated[
        str | None, Field(description="Отпечаток для approve; в ответах агенту — null")
    ] = None


class RiskView(ApiModel):
    score: Annotated[int, Field(ge=0, le=100)] | None = None
    level: RiskLevel
    factors: list[str]


class IntentView(ApiModel):
    id: str
    binding_code: str
    agent_id: str
    action: str
    params: dict[str, JsonValue]
    status: IntentStatus
    decision: DecisionView
    preview: PreviewView
    risk: RiskView
    reason: str | None = None
    created_at: datetime
    updated_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    expires_at: datetime | None = None
    cancel_reason: str | None = None
    closed_reason: Annotated[
        ClosedReason | None, Field(description="Заполнена, когда статус `invalidated`")
    ] = None
    session: str

    @classmethod
    def of(cls, intent: Intent, agent_fields: frozenset[str] | None = None) -> IntentView:
        """`agent_fields=None` — полный вид для человека; иначе значения состояния цели вне
        набора скрыты, score и доля остатка не отдаются (ответы агенту)."""
        preview = intent.preview
        before, after, diff = preview.before, preview.after, preview.diff
        risk = intent.risk
        score: int | None = risk.score
        level, factors = risk.level, risk.factors
        decided_by = intent.decided_by
        version: str | None = preview.version
        if agent_fields is not None:
            before = redact_object(before, agent_fields)
            after = redact_object(after, agent_fields)
            diff = visible_diff(diff, agent_fields)
            version = None
            score, level, factors = None, risk.agent_level, risk.factors_for_agent
            decided_by = AGENT_DECIDED_BY if decided_by is not None else None
        return cls.model_validate(
            {
                "id": intent.id,
                "agent_id": intent.agent_id,
                "action": str(intent.action),
                "params": jsonable(intent.params),
                "status": str(intent.status),
                "decision": {
                    "effect": str(intent.decision.effect),
                    "matched_rules": list(intent.decision.matched_rules),
                    "reasons": list(intent.decision.reasons),
                },
                "preview": {
                    "simulation": str(preview.simulation),
                    "reversibility": str(preview.reversibility),
                    "would_succeed": preview.would_succeed,
                    "effects": {
                        "before": jsonable(before),
                        "after": jsonable(after),
                        "diff": [
                            {
                                "path": d.path,
                                "before": jsonable(d.before),
                                "after": jsonable(d.after),
                            }
                            for d in diff
                        ],
                    },
                    "error": preview.error,
                    "version": version,
                },
                "risk": {
                    "score": score,
                    "level": str(level),
                    "factors": list(factors),
                },
                "reason": intent.reason,
                "created_at": intent.created_at,
                "updated_at": intent.updated_at,
                "decided_by": decided_by,
                "decided_at": intent.decided_at,
                "expires_at": intent.expires_at,
                "binding_code": intent.binding_code,
                "cancel_reason": intent.cancel_reason,
                "closed_reason": intent.closed_reason,
                "session": intent.session,
            }
        )


class PreviewResponse(ApiModel):
    intent: IntentView
    token: str | None = None
    token_expires_at: datetime | None = None

    @classmethod
    def of(cls, result: IntentResult) -> PreviewResponse:
        token = result.token
        return cls(
            intent=IntentView.of(result.intent, result.agent_fields),
            token=token.value if token else None,
            token_expires_at=token.expires_at if token else None,
        )


SNAPSHOTS = frozenset({"before", "after"})


class CompensationView(ApiModel):
    """Снимки — данные цели (у агента — по `agent_fields`); `error` — код шлюза или цели."""

    succeeded: bool
    before: dict[str, JsonValue] = Field(default_factory=dict)
    after: dict[str, JsonValue] = Field(default_factory=dict)
    error: str | None = None


class OperationView(ApiModel):
    id: str
    intent_id: str
    binding_code: str
    action: str
    params: dict[str, JsonValue]
    status: OperationStatus
    result: dict[str, JsonValue] | None = None
    compensation: CompensationView | None = None
    updated_at: datetime
    executed_at: datetime | None = None
    rolled_back_at: datetime | None = None

    @classmethod
    def of(cls, operation: Operation, agent_fields: frozenset[str] | None = None) -> OperationView:
        """`agent_fields` — как у `IntentView.of`: ответ и итог компенсации приходят от цели."""
        result, compensation = operation.result, operation.compensation_result
        if agent_fields is not None:
            result = redact_object(result, agent_fields)
            if compensation is not None:
                # Скрываются только снимки: succeeded и error данных цели не содержат.
                compensation = {
                    key: redact_object(value, agent_fields)
                    if key in SNAPSHOTS and isinstance(value, Mapping)
                    else value
                    for key, value in compensation.items()
                }
        return cls.model_validate(
            {
                "id": operation.id,
                "intent_id": operation.intent_id,
                "binding_code": binding_code(operation.intent_id),
                "action": str(operation.action),
                "params": jsonable(operation.params),
                "status": str(operation.status),
                "result": jsonable(result) if result else None,
                "compensation": jsonable(compensation),
                "updated_at": operation.updated_at,
                "executed_at": operation.executed_at,
                "rolled_back_at": operation.rolled_back_at,
            }
        )


class ExecuteResponse(ApiModel):
    operation: OperationView


class RollbackResponse(ApiModel):
    operation: OperationView


class ReconcileResponse(ApiModel):
    operation: OperationView
