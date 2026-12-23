from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta

from aff.gateway.application.audit import GATEWAY_ACTOR, AuditWriter
from aff.gateway.application.dto import AgentContext, IntentResult, PreviewCommand
from aff.gateway.application.notify import notify_safely
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.taint import SessionTaint
from aff.gateway.application.tokens import TokenService, token_event_data
from aff.gateway.domain.connectors import CONNECTOR_UNAVAILABLE, ActionSpec, SimulationResult
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import (
    ErrorCode,
    InvalidParamsError,
    TooManyPendingError,
    UnknownActionError,
)
from aff.gateway.domain.policy.evaluator import evaluate
from aff.gateway.domain.ports.connector import ConnectorPort, ConnectorRegistry
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.params_validator import ParamsValidator
from aff.gateway.domain.ports.system import Clock, IdGenerator
from aff.gateway.domain.ports.uow import UnitOfWork, UnitOfWorkFactory
from aff.gateway.domain.services.decision_combiner import combine
from aff.gateway.domain.services.risk_scorer import COUNTERPARTY_FIELD, RiskContext, score
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.gateway.domain.value_objects.enums import IntentStatus, Simulation
from aff.gateway.domain.value_objects.preview import Preview
from aff.shared.ids import IdPrefix
from aff.shared.jsontypes import JsonObject, JsonValue

ENDPOINT = "preview"
NOT_SIMULATED_ERROR = "not_simulated:policy_deny"
# Нейтральный вход для combine()/score(), когда политика уже дала deny.
NOT_SIMULATED = SimulationResult(ok=True, would_succeed=True)
UNAVAILABLE = CONNECTOR_UNAVAILABLE
# Иначе агент может завалить админа заявками, и настоящие потеряются среди них.
MAX_PENDING_PER_AGENT = 20
_FINAL_EVENT = {
    IntentStatus.DENIED: AuditEventType.INTENT_DENIED,
    IntentStatus.PENDING_APPROVAL: AuditEventType.APPROVAL_REQUESTED,
    IntentStatus.APPROVED: AuditEventType.TOKEN_ISSUED,
}


def invalid_fields(details: Mapping[str, object]) -> list[JsonValue]:
    """Только пути полей: отклонённые значения могут содержать PII."""
    errors = details.get("errors")
    if not isinstance(errors, list):
        return []
    return [str(e.get("field")) for e in errors if isinstance(e, Mapping)]


def decision_data(decision: Decision) -> JsonObject:
    return {
        "effect": str(decision.effect),
        "matched_rules": list(decision.matched_rules),
        "reasons": list(decision.reasons),
    }


class PreviewIntent:
    """Симуляция вне транзакции, затем решение и запись — в одной."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        validator: ParamsValidator,
        policies: PolicyHolder,
        tokens: TokenService,
        audit: AuditWriter,
        notifier: ApprovalNotifier,
        clock: Clock,
        ids: IdGenerator,
        approval_ttl: timedelta,
        taint: SessionTaint,
        max_pending: int = MAX_PENDING_PER_AGENT,
    ) -> None:
        self._uow = uow
        self._registry = registry
        self._validator = validator
        self._policies = policies
        self._tokens = tokens
        self._audit = audit
        self._notifier = notifier
        self._clock = clock
        self._ids = ids
        self._approval_ttl = approval_ttl
        self._taint = taint
        self._max_pending = max_pending

    async def __call__(self, ctx: AgentContext, cmd: PreviewCommand) -> IntentResult:
        action, found = self._resolve(cmd.action)
        if action is None or found is None:
            await self._reject_unknown(ctx, cmd.action)
            raise UnknownActionError(details={"action": cmd.action})
        connector, spec = found

        try:
            params = self._validator.validate(spec, cmd.params)
        except InvalidParamsError as exc:
            async with self._uow() as uow:
                await self._audit.agent_request(
                    uow,
                    ctx,
                    ENDPOINT,
                    str(exc.code),
                    data={"action": str(action), "fields": invalid_fields(exc.details)},
                )
                await uow.commit()
            raise

        policy_decision = evaluate(self._policies.current, action, ctx.agent_id, params)
        # Deny политики окончательный: dry run у цели даже не запрашивается, и агент ничего
        # не узнаёт о её состоянии.
        simulation = (
            None
            if policy_decision.effect is Effect.DENY
            else await self._simulate(connector, spec, params)
        )
        async with self._uow() as uow:
            # Метка проверяется при создании заявки: параметры заявки, созданной до чтения,
            # инъекция выбрать не могла (их хэш связан с токеном).
            tainted_by = await self._taint.sources(uow, ctx)
            decision = combine(policy_decision, spec, simulation or NOT_SIMULATED, tainted_by)
            seen = await self._counterparty_seen(uow, spec, params)
            risk = score(
                spec, params, simulation or NOT_SIMULATED, RiskContext(counterparty_seen=seen)
            )
            now = self._clock.now()
            pending = decision.effect is Effect.REQUIRE_APPROVAL
            if pending and await uow.intents.count_pending(ctx.agent_id, now) >= self._max_pending:
                await self._audit.agent_request(
                    uow,
                    ctx,
                    ENDPOINT,
                    str(ErrorCode.TOO_MANY_PENDING),
                    data={"action": str(action), "limit": self._max_pending},
                )
                await uow.commit()
                raise TooManyPendingError(details={"limit": self._max_pending})
            intent = Intent.create(
                id=self._ids.new(IdPrefix.INTENT),
                agent_id=ctx.agent_id,
                action=action,
                params=params,
                decision=decision,
                preview=self._preview(spec, simulation),
                risk=risk,
                now=now,
                reason=cmd.reason,
                expires_at=now + self._approval_ttl if pending else None,
                session=ctx.session,
            )
            token = (
                self._tokens.new_token(intent, now)
                if intent.status is IntentStatus.APPROVED
                else None
            )
            await uow.intents.add(intent)
            if token is not None:
                await uow.tokens.add(token)
            await self._record(
                uow,
                ctx,
                intent,
                policy_decision,
                simulation,
                token_data=(token_event_data(token) if token is not None else None),
            )
            await uow.commit()

        if intent.status is IntentStatus.PENDING_APPROVAL:
            await notify_safely(
                self._notifier.notify_pending(intent), "pending", intent_id=intent.id
            )
        issued = self._tokens.present(token, intent) if token is not None else None
        return IntentResult(intent, issued, spec.agent_fields)

    @staticmethod
    def _preview(spec: ActionSpec, simulation: SimulationResult | None) -> Preview:
        if simulation is None:
            return Preview(
                spec.simulation, spec.reversibility, would_succeed=False, error=NOT_SIMULATED_ERROR
            )
        return Preview(
            simulation=spec.simulation,
            reversibility=spec.reversibility,
            would_succeed=simulation.would_succeed,
            before=simulation.before,
            after=simulation.after,
            diff=simulation.diff,
            error=simulation.error,
        )

    def _resolve(
        self, raw: str
    ) -> tuple[ActionName | None, tuple[ConnectorPort, ActionSpec] | None]:
        try:
            action = ActionName.parse(raw)
        except UnknownActionError:
            return None, None
        return action, self._registry.find_action(action)

    async def _reject_unknown(self, ctx: AgentContext, raw: str) -> None:
        async with self._uow() as uow:
            await self._audit.agent_request(
                uow, ctx, ENDPOINT, "unknown_action", data={"action": raw}
            )
            await self._audit.write(
                uow,
                AuditEventType.INTENT_DENIED,
                actor=GATEWAY_ACTOR,
                data={"action": raw, "reason": "unknown_action"},
                agent_id=ctx.agent_id,
                request_id=ctx.request_id,
            )
            await uow.commit()

    @staticmethod
    async def _simulate(
        connector: ConnectorPort, spec: ActionSpec, params: JsonObject
    ) -> SimulationResult:
        if spec.simulation is Simulation.NONE:
            # Не fail-open: combine() поднимает `simulation: none` минимум до require_approval.
            return SimulationResult(ok=True, would_succeed=True)
        try:
            return await connector.simulate(spec, params)
        except Exception as exc:
            # Fail closed: любой дефект коннектора — проваленный shadow run, то есть deny.
            return SimulationResult.failed(f"simulation_error:{type(exc).__name__}")

    @staticmethod
    async def _counterparty_seen(
        uow: UnitOfWork, spec: ActionSpec, params: JsonObject
    ) -> bool | None:
        field = spec.hint(COUNTERPARTY_FIELD)
        value = params.get(field) if field else None
        if field is None or not isinstance(value, str):
            return None
        return await uow.operations.has_executed(spec.name, field, value)

    async def _record(
        self,
        uow: UnitOfWork,
        ctx: AgentContext,
        intent: Intent,
        policy_decision: Decision,
        simulation: SimulationResult | None,
        *,
        token_data: JsonObject | None,
    ) -> None:
        async def write(event: AuditEventType, actor: str, data: JsonObject) -> None:
            await self._audit.write(
                uow,
                event,
                actor=actor,
                data=data,
                agent_id=ctx.agent_id,
                intent_id=intent.id,
                request_id=ctx.request_id,
            )

        await self._audit.agent_request(
            uow,
            ctx,
            ENDPOINT,
            str(intent.status),
            data={"action": str(intent.action)},
            intent_id=intent.id,
        )
        await write(
            AuditEventType.POLICY_EVALUATED,
            GATEWAY_ACTOR,
            {
                "params_hash": str(intent.params_hash),
                "policy": decision_data(policy_decision),
                "decision": decision_data(intent.decision),
                "risk": {"score": intent.risk.score, "level": str(intent.risk.level)},
            },
        )
        if simulation is not None:
            await self._record_shadow(write, intent, simulation)
        final = _FINAL_EVENT[intent.status]
        data: JsonObject = (
            token_data
            if final is AuditEventType.TOKEN_ISSUED and token_data
            else {
                "effect": str(intent.decision.effect),
                "reasons": list(intent.decision.reasons),
            }
        )
        await write(final, GATEWAY_ACTOR, data)

    @staticmethod
    async def _record_shadow(
        write: Callable[[AuditEventType, str, JsonObject], Awaitable[None]],
        intent: Intent,
        simulation: SimulationResult,
    ) -> None:
        if simulation.ok:
            await write(
                AuditEventType.SHADOW_EXECUTED,
                GATEWAY_ACTOR,
                {
                    "simulation": str(intent.preview.simulation),
                    "would_succeed": simulation.would_succeed,
                    "changes": len(simulation.diff),
                    "error": simulation.error,
                },
            )
            return
        await write(AuditEventType.SHADOW_FAILED, GATEWAY_ACTOR, {"error": simulation.error})
        if simulation.error == UNAVAILABLE:
            await write(
                AuditEventType.CONNECTOR_UNAVAILABLE,
                GATEWAY_ACTOR,
                {"connector": intent.action.connector, "stage": "simulate"},
            )
