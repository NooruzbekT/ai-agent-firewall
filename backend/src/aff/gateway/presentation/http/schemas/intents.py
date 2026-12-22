from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue

from aff.gateway.application.dto import IntentResult
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.shared.crypto import canonical_json

MAX_REASON = 2000
MAX_PARAM_KEYS = 64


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


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Annotated[str, Field(min_length=1, max_length=129)]
    params: Params = Field(default_factory=dict)
    reason: Annotated[str | None, Field(max_length=MAX_REASON)] = None


class ExecuteRequest(BaseModel):
    """Отсутствующий токен здесь допускается, чтобы дать `token_missing`, а не 422."""

    model_config = ConfigDict(extra="forbid")
    token: Annotated[str | None, Field(max_length=4096)] = None
    action: Annotated[str, Field(min_length=1, max_length=129)]
    params: Params = Field(default_factory=dict)


class DecisionView(BaseModel):
    effect: Literal["allow", "require_approval", "deny"]
    matched_rules: list[str]
    reasons: list[str]


class DiffItemView(BaseModel):
    path: str
    before: JsonValue
    after: JsonValue


class EffectsView(BaseModel):
    before: dict[str, JsonValue]
    after: dict[str, JsonValue]
    diff: list[DiffItemView]


class PreviewView(BaseModel):
    simulation: Literal["native", "snapshot", "none"]
    reversibility: Literal["compensatable", "irreversible"]
    would_succeed: bool
    effects: EffectsView
    error: str | None = None


class RiskView(BaseModel):
    score: Annotated[int, Field(ge=0, le=100)]
    level: Literal["low", "medium", "high", "critical"]
    factors: list[str]


class IntentView(BaseModel):
    id: str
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

    @classmethod
    def of(cls, intent: Intent) -> IntentView:
        preview = intent.preview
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
                        "before": jsonable(preview.before),
                        "after": jsonable(preview.after),
                        "diff": [
                            {
                                "path": d.path,
                                "before": jsonable(d.before),
                                "after": jsonable(d.after),
                            }
                            for d in preview.diff
                        ],
                    },
                    "error": preview.error,
                },
                "risk": {
                    "score": intent.risk.score,
                    "level": str(intent.risk.level),
                    "factors": list(intent.risk.factors),
                },
                "reason": intent.reason,
                "created_at": intent.created_at,
                "updated_at": intent.updated_at,
                "decided_by": intent.decided_by,
                "decided_at": intent.decided_at,
                "expires_at": intent.expires_at,
            }
        )


class PreviewResponse(BaseModel):
    intent: IntentView
    token: str | None = None
    token_expires_at: datetime | None = None

    @classmethod
    def of(cls, result: IntentResult) -> PreviewResponse:
        token = result.token
        return cls(
            intent=IntentView.of(result.intent),
            token=token.value if token else None,
            token_expires_at=token.expires_at if token else None,
        )


class OperationView(BaseModel):
    id: str
    intent_id: str
    action: str
    params: dict[str, JsonValue]
    status: OperationStatus
    result: dict[str, JsonValue] | None = None
    compensation: dict[str, JsonValue] | None = None
    executed_at: datetime | None = None
    rolled_back_at: datetime | None = None

    @classmethod
    def of(cls, operation: Operation) -> OperationView:
        return cls.model_validate(
            {
                "id": operation.id,
                "intent_id": operation.intent_id,
                "action": str(operation.action),
                "params": jsonable(operation.params),
                "status": str(operation.status),
                "result": jsonable(operation.result) if operation.result else None,
                "compensation": jsonable(operation.compensation_result),
                "executed_at": operation.executed_at,
                "rolled_back_at": operation.rolled_back_at,
            }
        )


class ExecuteResponse(BaseModel):
    operation: OperationView


class RollbackResponse(BaseModel):
    operation: OperationView


class ReconcileResponse(BaseModel):
    operation: OperationView
