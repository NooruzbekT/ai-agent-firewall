from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import RowMapping

from aff.gateway.domain.entities.audit_event import AuditEvent, AuditEventType, AuditRecord
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.entities.operation import Operation
from aff.gateway.domain.entities.token import IntentToken
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import Reversibility, Simulation
from aff.gateway.domain.value_objects.fingerprint import ParamsFingerprint
from aff.gateway.domain.value_objects.preview import DiffItem, Preview
from aff.gateway.domain.value_objects.risk import RiskAssessment, RiskLevel
from aff.gateway.infrastructure.db.jsoncodec import dumps, loads
from aff.shared.jsontypes import JsonObject, JsonValue

type Row = RowMapping


def _object(text: str | None) -> JsonObject:
    return _mapping(loads(text)) if text is not None else {}


def _mapping(value: JsonValue) -> JsonObject:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("expected a JSON object")
    return value


def _strings(value: JsonValue) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("expected a JSON array")
    return tuple(str(item) for item in value)


def decision_to_json(decision: Decision) -> JsonObject:
    return {
        "effect": str(decision.effect),
        "matched_rules": list(decision.matched_rules),
        "reasons": list(decision.reasons),
    }


def decision_from_json(data: JsonObject) -> Decision:
    return Decision(
        Effect(str(data["effect"])), _strings(data["matched_rules"]), _strings(data["reasons"])
    )


def preview_to_json(preview: Preview) -> JsonObject:
    return {
        "simulation": str(preview.simulation),
        "reversibility": str(preview.reversibility),
        "would_succeed": preview.would_succeed,
        "before": preview.before,
        "after": preview.after,
        "diff": [{"path": d.path, "before": d.before, "after": d.after} for d in preview.diff],
        "error": preview.error,
    }


def preview_from_json(data: JsonObject) -> Preview:
    diff = data["diff"]
    if not isinstance(diff, list):
        raise ValueError("preview diff must be an array")
    items = []
    for item in diff:
        if not isinstance(item, Mapping):
            raise ValueError("diff item must be an object")
        items.append(DiffItem(str(item["path"]), item.get("before"), item.get("after")))
    error = data.get("error")
    return Preview(
        simulation=Simulation(str(data["simulation"])),
        reversibility=Reversibility(str(data["reversibility"])),
        would_succeed=data["would_succeed"] is True,
        before=_mapping(data.get("before")),
        after=_mapping(data.get("after")),
        diff=tuple(items),
        error=str(error) if error is not None else None,
    )


def risk_to_json(risk: RiskAssessment) -> JsonObject:
    data: dict[str, JsonValue] = {
        "score": risk.score,
        "level": str(risk.level),
        "factors": list(risk.factors),
    }
    if risk.agent_score is not None:
        data["agent_score"] = risk.agent_score
    if risk.agent_factors is not None:
        data["agent_factors"] = list(risk.agent_factors)
    return data


def risk_from_json(data: JsonObject) -> RiskAssessment:
    agent_factors = data.get("agent_factors")
    return RiskAssessment(
        _score(data["score"]),
        RiskLevel(str(data["level"])),
        _strings(data["factors"]),
        _score(data["agent_score"]) if "agent_score" in data else None,
        _strings(agent_factors) if agent_factors is not None else None,
    )


def _score(value: JsonValue) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("risk score must be an integer")
    return value


def intent_to_row(intent: Intent) -> dict[str, Any]:
    return {
        "id": intent.id,
        "agent_id": intent.agent_id,
        "action": str(intent.action),
        "params_json": dumps(intent.params),
        "params_hash": intent.params_hash.value,
        "status": str(intent.status),
        "decision_json": dumps(decision_to_json(intent.decision)),
        "preview_json": dumps(preview_to_json(intent.preview)),
        "risk_json": dumps(risk_to_json(intent.risk)),
        "reason": intent.reason,
        "created_at": intent.created_at,
        "updated_at": intent.updated_at,
        "decided_by": intent.decided_by,
        "decided_at": intent.decided_at,
        "expires_at": intent.expires_at,
        "cancel_reason": intent.cancel_reason,
        "session": intent.session,
    }


def intent_from_row(row: Row) -> Intent:
    return Intent(
        id=row["id"],
        agent_id=row["agent_id"],
        action=ActionName.parse(row["action"]),
        params=_object(row["params_json"]),
        params_hash=ParamsFingerprint(row["params_hash"]),
        status=row["status"],
        decision=decision_from_json(_object(row["decision_json"])),
        preview=preview_from_json(_object(row["preview_json"])),
        risk=risk_from_json(_object(row["risk_json"])),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        reason=row["reason"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        expires_at=row["expires_at"],
        cancel_reason=row["cancel_reason"],
        session=row["session"],
    )


def token_to_row(token: IntentToken) -> dict[str, Any]:
    return {
        "jti": token.jti,
        "intent_id": token.intent_id,
        "params_hash": token.params_hash.value,
        "status": str(token.status),
        "issued_at": token.issued_at,
        "expires_at": token.expires_at,
        "used_at": token.used_at,
        "revoked_reason": token.revoked_reason,
    }


def token_from_row(row: Row) -> IntentToken:
    return IntentToken(
        jti=row["jti"],
        intent_id=row["intent_id"],
        params_hash=ParamsFingerprint(row["params_hash"]),
        status=row["status"],
        issued_at=row["issued_at"],
        expires_at=row["expires_at"],
        used_at=row["used_at"],
        revoked_reason=row["revoked_reason"],
    )


def operation_to_row(operation: Operation) -> dict[str, Any]:
    compensation_result = operation.compensation_result
    return {
        "id": operation.id,
        "intent_id": operation.intent_id,
        "action": str(operation.action),
        "params_json": dumps(operation.params),
        "status": str(operation.status),
        "external_ref": operation.external_ref,
        "result_json": dumps(operation.result),
        "compensation_data_json": dumps(operation.compensation_data),
        "compensation_result_json": (
            dumps(compensation_result) if compensation_result is not None else None
        ),
        "executed_at": operation.executed_at,
        "rolled_back_at": operation.rolled_back_at,
        "updated_at": operation.updated_at,
    }


def operation_from_row(row: Row) -> Operation:
    compensation_result = row["compensation_result_json"]
    return Operation(
        id=row["id"],
        intent_id=row["intent_id"],
        action=ActionName.parse(row["action"]),
        params=_object(row["params_json"]),
        status=row["status"],
        updated_at=row["updated_at"],
        external_ref=row["external_ref"],
        result=_object(row["result_json"]),
        compensation_data=_object(row["compensation_data_json"]),
        compensation_result=(
            _object(compensation_result) if compensation_result is not None else None
        ),
        executed_at=row["executed_at"],
        rolled_back_at=row["rolled_back_at"],
    )


def audit_to_row(record: AuditRecord) -> dict[str, Any]:
    event = record.event
    return {
        "seq": record.seq,
        "id": event.id,
        "ts": event.ts,
        "event": str(event.event),
        "actor": event.actor,
        "agent_id": event.agent_id,
        "intent_id": event.intent_id,
        "operation_id": event.operation_id,
        "request_id": event.request_id,
        "data_json": dumps(event.data),
        "prev_hash": record.prev_hash,
        "hash": record.hash,
    }


def audit_from_row(row: Row) -> AuditRecord:
    event = AuditEvent(
        id=row["id"],
        ts=row["ts"],
        event=AuditEventType(row["event"]),
        actor=row["actor"],
        data=_object(row["data_json"]),
        agent_id=row["agent_id"],
        intent_id=row["intent_id"],
        operation_id=row["operation_id"],
        request_id=row["request_id"],
    )
    return AuditRecord(seq=row["seq"], event=event, prev_hash=row["prev_hash"], hash=row["hash"])
