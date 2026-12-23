from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.entities.intent import DEFAULT_SESSION, Intent
from aff.gateway.domain.entities.operation import Operation
from aff.shared.jsontypes import JsonObject


@dataclass(frozen=True, slots=True)
class AgentContext:
    agent_id: str
    request_id: str | None = None
    # Запуск агента (`X-Agent-Session`); без заголовка все вызовы агента — один сеанс.
    session: str = DEFAULT_SESSION

    @property
    def actor(self) -> str:
        return f"agent:{self.agent_id}"


@dataclass(frozen=True, slots=True)
class PreviewCommand:
    action: str
    params: Mapping[str, object] = field(default_factory=dict)
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ExecuteCommand:
    intent_id: str
    token: str
    action: str
    params: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    value: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IntentResult:
    intent: Intent
    token: IssuedToken | None = None
    agent_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ExecuteResult:
    operation: Operation
    agent_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class RollbackResult:
    operation: Operation
    agent_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ActionInfo:
    spec: ActionSpec
    schema: JsonObject
