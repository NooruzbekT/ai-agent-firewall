from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import ConfigDict, JsonValue

from aff.gateway.application.admin.connectors import ConnectorStatus
from aff.gateway.application.admin.policies import ActivePolicy
from aff.gateway.application.admin.queries import IntentDetails
from aff.gateway.application.admin.summary import APPROVAL_STATS_WINDOW, Summary
from aff.gateway.domain.entities.audit_event import (
    AuditEventType,
    AuditRecord,
    ChainVerification,
)
from aff.gateway.domain.policy.model import Operator
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.presentation.http.schemas.catalog import ActionView
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.gateway.presentation.http.schemas.intents import IntentView, OperationView
from aff.shared.api import ApiModel


class ChaosMode(StrEnum):
    NONE = "none"
    ERROR_500 = "error_500"
    TIMEOUT = "timeout"
    SLOW = "slow"
    FAIL_COMPENSATION = "fail_compensation"


class IntentsPage(ApiModel):
    items: list[IntentView]
    next_cursor: str | None = None


class AdminIntentView(ApiModel):
    intent: IntentView
    operation: OperationView | None = None

    @classmethod
    def of(cls, details: IntentDetails) -> AdminIntentView:
        operation = details.operation
        return cls(
            intent=IntentView.of(details.intent),
            operation=OperationView.of(operation) if operation is not None else None,
        )


class OperationsPage(ApiModel):
    items: list[OperationView]
    next_cursor: str | None = None


class AuditEventView(ApiModel):
    id: str
    seq: int
    ts: datetime
    event: AuditEventType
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
            event=event.event,
            actor=event.actor,
            agent_id=event.agent_id,
            intent_id=event.intent_id,
            operation_id=event.operation_id,
            request_id=event.request_id,
            data=jsonable(event.data),
            prev_hash=record.prev_hash,
            hash=record.hash,
        )


class AuditPage(ApiModel):
    items: list[AuditEventView]
    next_cursor: str | None = None


class AuditVerifyView(ApiModel):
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


class ConditionView(ApiModel):
    field: str
    op: Operator
    value: JsonValue


class RuleView(ApiModel):
    id: str
    action: str
    effect: Effect
    reason: str | None = None
    agents: list[str] | None = None
    conditions: list[ConditionView]


class ReadRuleView(ApiModel):
    resource: str
    agents: list[str] | None = None


class PolicyView(ApiModel):
    raw: str
    default_effect: Literal["require_approval", "deny"]
    rules: list[RuleView]
    reads: list[ReadRuleView]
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
                "reads": [
                    {
                        "resource": read.resource,
                        "agents": list(read.agents) if read.agents is not None else None,
                    }
                    for read in policy.reads
                ],
                "warnings": list(active.warnings),
            }
        )


class ResourceInfoView(ApiModel):
    name: str
    description: str = ""
    agent_fields: list[str]
    untrusted_fields: list[str]


def _chaos(mode: str | None) -> ChaosMode | None:
    """Режим сбоя сообщает цель: незнакомое значение — None, а не 500 всей страницы."""
    try:
        return ChaosMode(mode) if mode is not None else None
    except ValueError:
        return None


class ConnectorView(ApiModel):
    name: str
    healthy: bool
    demo_controls: bool
    chaos_mode: ChaosMode | None = None
    resources: list[ResourceInfoView]
    actions: list[ActionView]

    @classmethod
    def of(cls, status: ConnectorStatus) -> ConnectorView:
        return cls(
            name=status.name,
            healthy=status.healthy,
            demo_controls=status.demo_controls,
            chaos_mode=_chaos(status.chaos_mode),
            resources=[
                ResourceInfoView(
                    name=r.name,
                    description=r.description,
                    agent_fields=sorted(r.agent_fields),
                    untrusted_fields=sorted(r.untrusted_fields),
                )
                for r in status.resources
            ],
            actions=[ActionView.of(info) for info in status.actions],
        )


class ConnectorsResponse(ApiModel):
    items: list[ConnectorView]


class ChaosRequest(ApiModel):
    model_config = ConfigDict(extra="forbid")
    mode: ChaosMode


class ChaosView(ApiModel):
    connector: str
    mode: ChaosMode


class ResetItemView(ApiModel):
    connector: str
    ok: bool
    error: str | None = None


class ResetView(ApiModel):
    items: list[ResetItemView]


class CountersView(ApiModel):
    agent_requests: int
    intents: dict[IntentStatus, int]
    operations: dict[OperationStatus, int]
    bypass_attempts: int = 0


class ApprovalStatsView(ApiModel):
    window_hours: int
    decided: int
    approved: int
    rejected: int
    approval_rate: float | None = None
    median_decision_seconds: float | None = None


class ResourceView(ApiModel):
    connector: str
    resource: str
    data: dict[str, JsonValue] | None = None
    error: str | None = None


class SummaryView(ApiModel):
    counters: CountersView
    approvals: ApprovalStatsView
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
            approvals=ApprovalStatsView(
                window_hours=int(APPROVAL_STATS_WINDOW.total_seconds() // 3600),
                decided=summary.approvals.decided,
                approved=summary.approvals.approved,
                rejected=summary.approvals.rejected,
                approval_rate=summary.approvals.approval_rate,
                median_decision_seconds=summary.approvals.median_decision_seconds,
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
