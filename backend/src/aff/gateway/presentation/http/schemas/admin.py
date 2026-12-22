from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from aff.gateway.application.admin.connectors import ConnectorStatus
from aff.gateway.application.admin.policies import ActivePolicy
from aff.gateway.application.admin.queries import IntentDetails
from aff.gateway.application.admin.summary import Summary
from aff.gateway.domain.entities.audit_event import AuditRecord, ChainVerification
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.presentation.http.schemas.catalog import ActionView
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.gateway.presentation.http.schemas.intents import IntentView, OperationView

ChaosMode = Literal["none", "error_500", "timeout", "slow", "fail_compensation"]


class IntentsPage(BaseModel):
    items: list[IntentView]
    next_cursor: str | None = None


class AdminIntentView(BaseModel):
    intent: IntentView
    operation: OperationView | None = None

    @classmethod
    def of(cls, details: IntentDetails) -> AdminIntentView:
        operation = details.operation
        return cls(
            intent=IntentView.of(details.intent),
            operation=OperationView.of(operation) if operation is not None else None,
        )


class OperationsPage(BaseModel):
    items: list[OperationView]
    next_cursor: str | None = None


class AuditEventView(BaseModel):
    id: str
    seq: int
    ts: datetime
    event: str
    actor: str
    agent_id: str | None = None
    intent_id: str | None = None
    operation_id: str | None = None
    request_id: str | None = None
    data: dict[str, JsonValue]
    prev_hash: str
    hash: str

    @classmethod
    def of(cls, record: AuditRecord) -> AuditEventView:
        event = record.event
        return cls(
            id=event.id,
            seq=record.seq,
            ts=event.ts,
            event=str(event.event),
            actor=event.actor,
            agent_id=event.agent_id,
            intent_id=event.intent_id,
            operation_id=event.operation_id,
            request_id=event.request_id,
            data=jsonable(event.data),
            prev_hash=record.prev_hash,
            hash=record.hash,
        )


class AuditPage(BaseModel):
    items: list[AuditEventView]
    next_cursor: str | None = None


class AuditVerifyView(BaseModel):
    valid: bool
    checked: int
    broken_at: int | None = None
    anchor_mismatch: bool = False

    @classmethod
    def of(cls, result: ChainVerification) -> AuditVerifyView:
        return cls(
            valid=result.valid,
            checked=result.checked,
            broken_at=result.broken_at,
            anchor_mismatch=result.anchor_mismatch,
        )


class ConditionView(BaseModel):
    field: str
    op: str
    value: JsonValue


class RuleView(BaseModel):
    id: str
    action: str
    effect: Literal["allow", "require_approval", "deny"]
    reason: str | None = None
    agents: list[str] | None = None
    conditions: list[ConditionView]


class PolicyView(BaseModel):
    raw: str
    default_effect: Literal["require_approval", "deny"]
    rules: list[RuleView]
    warnings: list[str]

    @classmethod
    def of(cls, active: ActivePolicy) -> PolicyView:
        policy = active.policy
        return cls.model_validate(
            {
                "raw": active.raw,
                "default_effect": str(policy.default_effect),
                "rules": [
                    {
                        "id": rule.id,
                        "action": rule.action,
                        "effect": str(rule.effect),
                        "reason": rule.reason,
                        "agents": list(rule.agents) if rule.agents is not None else None,
                        "conditions": [
                            {"field": c.field, "op": str(c.op), "value": jsonable(c.value)}
                            for c in rule.conditions
                        ],
                    }
                    for rule in policy.rules
                ],
                "warnings": list(active.warnings),
            }
        )


class ResourceInfoView(BaseModel):
    name: str
    description: str = ""


class ConnectorView(BaseModel):
    name: str
    healthy: bool
    demo_controls: bool
    chaos_mode: str | None = None
    resources: list[ResourceInfoView]
    actions: list[ActionView]

    @classmethod
    def of(cls, status: ConnectorStatus) -> ConnectorView:
        return cls(
            name=status.name,
            healthy=status.healthy,
            demo_controls=status.demo_controls,
            chaos_mode=status.chaos_mode,
            resources=[
                ResourceInfoView(name=r.name, description=r.description) for r in status.resources
            ],
            actions=[ActionView.of(info) for info in status.actions],
        )


class ConnectorsResponse(BaseModel):
    items: list[ConnectorView]


class ChaosRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: ChaosMode


class ChaosView(BaseModel):
    connector: str
    mode: ChaosMode


class ResetItemView(BaseModel):
    connector: str
    ok: bool
    error: str | None = None


class ResetView(BaseModel):
    items: list[ResetItemView]


class CountersView(BaseModel):
    agent_requests: int
    intents: dict[IntentStatus, int]
    operations: dict[OperationStatus, int]
    bypass_attempts: int = 0


class ResourceView(BaseModel):
    connector: str
    resource: str
    data: dict[str, JsonValue] | None = None
    error: str | None = None


class SummaryView(BaseModel):
    counters: CountersView
    resources: list[ResourceView]
    audit_valid: bool
    audit_checked: int

    @classmethod
    def of(cls, summary: Summary) -> SummaryView:
        return cls(
            counters=CountersView(
                agent_requests=summary.agent_requests,
                intents={s: summary.intents.get(s, 0) for s in IntentStatus},
                operations={s: summary.operations.get(s, 0) for s in OperationStatus},
                bypass_attempts=summary.bypass_attempts,
            ),
            resources=[
                ResourceView(
                    connector=r.connector,
                    resource=r.resource,
                    data=jsonable(r.data) if r.data is not None else None,
                    error=r.error,
                )
                for r in summary.resources
            ],
            audit_valid=summary.audit.valid,
            audit_checked=summary.audit.checked,
        )
