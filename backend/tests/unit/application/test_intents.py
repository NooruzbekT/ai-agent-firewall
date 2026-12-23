from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from aff.gateway.application import retry as retry_module
from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.auth import AdminAuthenticator, AgentAuthenticator
from aff.gateway.application.dto import AgentContext, ExecuteCommand, PreviewCommand
from aff.gateway.application.intents.decide import ApproveIntent, RejectIntent
from aff.gateway.application.intents.execute import ExecuteIntent
from aff.gateway.application.intents.expire import ExpireStaleIntents
from aff.gateway.application.intents.get import GetIntent
from aff.gateway.application.intents.preview import PreviewIntent
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.application.taint import SessionTaint
from aff.gateway.application.tokens import TokenService
from aff.gateway.bootstrap.settings import parse_agent_keys
from aff.gateway.domain.connectors import (
    INVALID_PATH_VALUE,
    ActionSpec,
    ExecutionOutcome,
    ExecutionResult,
    SimulationResult,
)
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.errors import (
    ApprovalPendingError,
    ConnectorUnavailableError,
    DomainError,
    ErrorCode,
    IntentDeniedError,
    IntentNotFoundError,
    InvalidStateError,
    TokenInvalidError,
    TokenMissingError,
    TooManyPendingError,
    UpstreamError,
)
from aff.gateway.domain.ports.policy_source import LoadedPolicy
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.enums import (
    IntentStatus,
    OperationStatus,
    Reversibility,
    Simulation,
    TokenStatus,
)
from aff.gateway.infrastructure.connectors.manifest import load_manifest, parse_field
from aff.gateway.infrastructure.connectors.registry import InMemoryConnectorRegistry
from aff.gateway.infrastructure.connectors.schema_builder import PydanticParamsValidator
from aff.gateway.infrastructure.policies.yaml_source import parse_policy
from aff.gateway.infrastructure.security.hmac_token_signer import HmacTokenSigner
from aff.gateway.presentation.http.errors import STATUS
from tests.fakes.connectors import FakeConnector, FakeNotifier
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.uow import InMemoryUnitOfWorkFactory

CONFIG = Path(__file__).parents[3] / "config"
AGENT = AgentContext("demo-agent", "req_1")
OTHER = AgentContext("other-agent", "req_2")
TRANSFER = {"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "250.00"}
LOOKUP = ActionSpec(
    name=ActionName("bank", "lookup"),
    fields=(parse_field("account", "str"),),
    simulation=Simulation.NONE,
    reversibility=Reversibility.COMPENSATABLE,
)
POLICY = parse_policy(
    """
default_effect: deny
rules:
  - {id: transfer-allow, action: bank.transfer, effect: allow}
  - {id: lookup-allow, action: bank.lookup, effect: allow}
  - id: big
    action: bank.transfer
    effect: require_approval
    conditions: [{field: amount, op: gt, value: 1000}]
"""
)


class StaticPolicy:
    def load(self) -> LoadedPolicy:
        return LoadedPolicy(POLICY, "")


@dataclass
class App:
    uow: InMemoryUnitOfWorkFactory
    connector: FakeConnector
    notifier: FakeNotifier
    clock: FixedClock
    preview: PreviewIntent
    execute: ExecuteIntent
    get: GetIntent
    approve: ApproveIntent
    reject: RejectIntent
    expire: ExpireStaleIntents


@pytest.fixture
def app(clock: FixedClock, ids: SeqIdGenerator) -> App:
    specs = (*load_manifest(CONFIG / "connectors" / "bank.yaml").specs, LOOKUP)
    connector = FakeConnector("bank", specs)
    registry = InMemoryConnectorRegistry([connector])
    uow = InMemoryUnitOfWorkFactory()
    notifier = FakeNotifier()
    validator = PydanticParamsValidator()
    signer = HmacTokenSigner("secret")
    audit = AuditWriter(clock, ids)
    tokens = TokenService(signer, ids, timedelta(seconds=120))
    policies = PolicyHolder(StaticPolicy())
    return App(
        uow=uow,
        connector=connector,
        notifier=notifier,
        clock=clock,
        preview=PreviewIntent(
            uow=uow,
            registry=registry,
            validator=validator,
            policies=policies,
            tokens=tokens,
            audit=audit,
            notifier=notifier,
            clock=clock,
            ids=ids,
            approval_ttl=timedelta(seconds=600),
            taint=SessionTaint(clock=clock, ttl=timedelta(seconds=900)),
        ),
        execute=ExecuteIntent(
            uow=uow,
            registry=registry,
            validator=validator,
            policies=policies,
            signer=signer,
            audit=audit,
            notifier=notifier,
            clock=clock,
            ids=ids,
        ),
        get=GetIntent(uow=uow, registry=registry, tokens=tokens, audit=audit, clock=clock),
        approve=ApproveIntent(
            uow=uow, audit=audit, notifier=notifier, clock=clock, tokens=tokens, policies=policies
        ),
        reject=RejectIntent(uow=uow, audit=audit, notifier=notifier, clock=clock),
        expire=ExpireStaleIntents(uow=uow, audit=audit, notifier=notifier, clock=clock, batch=2),
    )


async def approved(app: App) -> tuple[str, str]:
    result = await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))
    assert result.token is not None
    return result.intent.id, result.token.value


class TestPreview:
    async def test_allow_issues_token_bound_to_intent(self, app: App) -> None:
        result = await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))
        assert result.intent.status is IntentStatus.APPROVED
        assert result.token is not None
        assert result.intent.expires_at == result.token.expires_at
        assert result.intent.params["amount"] == Decimal("250.00")
        assert app.uow.events() == [
            "agent_request",
            "policy_evaluated",
            "shadow_executed",
            "token_issued",
        ]

    async def test_simulation_exception_fails_closed(self, app: App) -> None:
        app.connector.raise_on_simulate = RuntimeError("boom")
        result = await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))
        assert result.intent.status is IntentStatus.DENIED
        assert result.token is None
        assert result.intent.preview.error == "simulation_error:RuntimeError"
        assert "shadow_failed" in app.uow.events()

    async def test_unavailable_connector_is_audited(self, app: App) -> None:
        app.connector.simulation = SimulationResult.failed("connector_unavailable")
        result = await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))
        assert result.intent.status is IntentStatus.DENIED
        assert "connector_unavailable" in app.uow.events()

    async def test_no_simulation_skips_connector_and_needs_human(self, app: App) -> None:
        result = await app.preview(AGENT, PreviewCommand("bank.lookup", {"account": "A"}))
        assert app.connector.simulated == []
        assert result.intent.status is IntentStatus.PENDING_APPROVAL
        assert "manifest:simulation_none" in result.intent.decision.matched_rules

    async def test_policy_deny_skips_simulation(self, app: App) -> None:
        params = {"account": "ACC-1003"}
        result = await app.preview(AGENT, PreviewCommand("bank.close_account", params))
        assert result.intent.status is IntentStatus.DENIED
        assert app.connector.simulated == []
        preview = result.intent.preview
        assert (preview.before, preview.after, preview.diff) == ({}, {}, ())
        assert preview.error == "not_simulated:policy_deny"
        assert app.uow.events() == ["agent_request", "policy_evaluated", "intent_denied"]

    async def test_notifier_failure_does_not_change_outcome(self, app: App) -> None:
        app.notifier.fail = True
        params = {**TRANSFER, "amount": "2000"}
        result = await app.preview(AGENT, PreviewCommand("bank.transfer", params))
        assert result.intent.status is IntentStatus.PENDING_APPROVAL
        assert result.intent.id in app.uow.store.intents

    async def test_open_approvals_per_agent_are_capped(self, app: App) -> None:
        app.preview._max_pending = 2
        big = PreviewCommand("bank.transfer", {**TRANSFER, "amount": "2000"})
        for _ in range(2):
            await app.preview(AGENT, big)
        with pytest.raises(TooManyPendingError):
            await app.preview(AGENT, big)
        assert len(app.uow.store.intents) == 2
        assert len(app.notifier.pending) == 2
        assert app.uow.store.audit[-1].event.data["outcome"] == "too_many_pending"
        assert STATUS[ErrorCode.TOO_MANY_PENDING] == 429
        allowed = await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))
        assert allowed.intent.status is IntentStatus.APPROVED

    async def test_withdrawn_request_keeps_its_slot_until_it_would_expire(self, app: App) -> None:
        app.preview._max_pending = 1
        big = PreviewCommand("bank.transfer", {**TRANSFER, "amount": "2000"})
        withdrawn = (await app.preview(AGENT, big)).intent.id
        auto = (await app.preview(AGENT, PreviewCommand("bank.transfer", TRANSFER))).intent.id
        for intent_id in (withdrawn, auto):
            app.uow.store.intents[intent_id].cancel(app.clock.now())

        with pytest.raises(TooManyPendingError):
            await app.preview(AGENT, big)
        app.clock.advance(599)
        with pytest.raises(TooManyPendingError):
            await app.preview(AGENT, big)
        app.clock.advance(1)
        assert (await app.preview(AGENT, big)).intent.status is IntentStatus.PENDING_APPROVAL
        other = await app.preview(OTHER, big)
        assert other.intent.status is IntentStatus.PENDING_APPROVAL


class TestExecute:
    async def test_connector_exception_is_unknown(self, app: App) -> None:
        intent_id, token = await approved(app)
        app.connector.raise_on_execute = RuntimeError("connection reset")
        result = await app.execute(
            AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER)
        )
        assert result.operation.status is OperationStatus.UNKNOWN
        assert app.uow.store.intents[intent_id].status is IntentStatus.UNKNOWN
        assert app.uow.events()[-1] == "operation_unknown"

    async def test_outcome_survives_a_locked_database(
        self, app: App, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(retry_module, "FINISH_DELAYS", (0, 0, 0))
        intent_id, token = await approved(app)
        original = app.connector.execute

        async def locked_after_call(*args: Any) -> ExecutionResult:
            result = await original(*args)
            app.uow.failing_commits = 2
            return result

        monkeypatch.setattr(app.connector, "execute", locked_after_call)
        result = await app.execute(
            AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER)
        )
        assert result.operation.status is OperationStatus.EXECUTED
        assert app.uow.store.operations[result.operation.id].status is OperationStatus.EXECUTED
        assert app.uow.events()[-1] == "operation_executed"

    async def test_outcome_lost_after_all_retries_raises(
        self, app: App, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(retry_module, "FINISH_DELAYS", (0,))
        intent_id, token = await approved(app)
        original = app.connector.execute

        async def locked_after_call(*args: Any) -> ExecutionResult:
            result = await original(*args)
            app.uow.failing_commits = 2
            return result

        monkeypatch.setattr(app.connector, "execute", locked_after_call)
        with pytest.raises(RuntimeError, match="locked"):
            await app.execute(AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER))
        assert app.uow.store.intents[intent_id].status is IntentStatus.EXECUTING

    async def test_executes_stored_params_with_intent_key(self, app: App) -> None:
        intent_id, token = await approved(app)
        await app.execute(
            AGENT, ExecuteCommand(intent_id, token, "bank.transfer", {**TRANSFER, "amount": 250})
        )
        params, key = app.connector.executed[0]
        assert key == intent_id
        assert params["amount"] == Decimal("250.00")

    async def test_unavailable_is_failed_and_reported(self, app: App) -> None:
        intent_id, token = await approved(app)
        app.connector.execution = ExecutionResult(
            ExecutionOutcome.FAILED, error="connector_unavailable"
        )
        with pytest.raises(ConnectorUnavailableError) as raised:
            await app.execute(AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER))
        operation_id = raised.value.details["operation_id"]
        assert app.uow.store.operations[str(operation_id)].status is OperationStatus.FAILED
        assert app.uow.events()[-2:] == ["operation_failed", "connector_unavailable"]

    @pytest.mark.parametrize("token", ["", "forged.token"])
    async def test_tokenless_execute_explains_why(self, app: App, token: str) -> None:
        denied = await app.preview(AGENT, PreviewCommand("bank.close_account", {"account": "A"}))
        pending = await app.preview(
            AGENT, PreviewCommand("bank.transfer", {**TRANSFER, "amount": "2000"})
        )
        cases: list[tuple[AgentContext, str, type[DomainError]]] = [
            (AGENT, denied.intent.id, IntentDeniedError),
            (AGENT, pending.intent.id, ApprovalPendingError),
            (OTHER, pending.intent.id, TokenInvalidError if token else TokenMissingError),
        ]
        for ctx, intent_id, error in cases:
            with pytest.raises(error):
                await app.execute(ctx, ExecuteCommand(intent_id, token, "bank.close_account", {}))
        assert app.connector.executed == []

    async def test_rejected_token_is_not_tied_to_path_intent(self, app: App) -> None:
        intent_id, _ = await approved(app)
        seen = len(app.uow.store.audit)
        with pytest.raises(TokenMissingError):
            await app.execute(AGENT, ExecuteCommand(intent_id, "", "bank.transfer", TRANSFER))
        rejected = [r.event for r in app.uow.store.audit[seen:]]
        assert [str(e.event) for e in rejected] == ["agent_request", "token_rejected"]
        assert all(e.intent_id is None for e in rejected)

    async def test_foreign_intent_is_not_found_even_with_its_token(self, app: App) -> None:
        intent_id, token = await approved(app)
        command = ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER)
        await app.execute(AGENT, command)
        with pytest.raises(IntentNotFoundError):
            await app.execute(OTHER, command)

    async def test_business_failure_is_upstream_error(self, app: App) -> None:
        intent_id, token = await approved(app)
        app.connector.execution = ExecutionResult(ExecutionOutcome.FAILED, error="limit")
        with pytest.raises(UpstreamError, match="limit"):
            await app.execute(AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER))

    async def test_unsafe_path_value_says_request_was_not_sent(self, app: App) -> None:
        intent_id, token = await approved(app)
        app.connector.execution = ExecutionResult(ExecutionOutcome.FAILED, error=INVALID_PATH_VALUE)
        with pytest.raises(UpstreamError, match="Request was not sent") as raised:
            await app.execute(AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER))
        assert raised.value.details["intent_id"] == intent_id


class TestDecide:
    async def pending(self, app: App) -> str:
        params = {**TRANSFER, "amount": "2000"}
        result = await app.preview(AGENT, PreviewCommand("bank.transfer", params))
        return result.intent.id

    async def test_approve_issues_token_visible_to_agent(self, app: App) -> None:
        intent_id = await self.pending(app)
        assert (await app.get(AGENT, intent_id)).token is None
        await app.approve(intent_id, by="web:admin")
        polled = await app.get(AGENT, intent_id)
        assert polled.token is not None
        assert polled.intent.expires_at == polled.token.expires_at
        assert app.notifier.decided == [intent_id]

    async def test_token_hidden_after_expiry(self, app: App) -> None:
        intent_id = await self.pending(app)
        await app.approve(intent_id, by="web:admin")
        app.clock.advance(120)
        assert (await app.get(AGENT, intent_id)).token is None

    async def test_cannot_decide_twice(self, app: App) -> None:
        intent_id = await self.pending(app)
        await app.reject(intent_id, by="web:admin")
        with pytest.raises(InvalidStateError):
            await app.approve(intent_id, by="web:admin")
        with pytest.raises(InvalidStateError):
            await app.reject(intent_id, by="web:admin")

    async def test_only_pending_can_be_approved(self, app: App) -> None:
        intent_id, _ = await approved(app)
        with pytest.raises(InvalidStateError):
            await app.approve(intent_id, by="web:admin")
        with pytest.raises(IntentNotFoundError):
            await app.approve("int_missing", by="web:admin")

    async def test_overdue_reject_expires(self, app: App) -> None:
        intent_id = await self.pending(app)
        app.clock.advance(600)
        with pytest.raises(InvalidStateError):
            await app.reject(intent_id, by="web:admin")
        assert app.uow.store.intents[intent_id].status is IntentStatus.EXPIRED
        assert app.uow.events()[-1] == "approval_expired"
        assert app.notifier.decided == [intent_id]


class TestExpire:
    async def pending(self, app: App) -> str:
        params = {**TRANSFER, "amount": "2000"}
        return (await app.preview(AGENT, PreviewCommand("bank.transfer", params))).intent.id

    async def test_overdue_approval_expires_at_the_deadline(self, app: App) -> None:
        intent_id = await self.pending(app)
        app.clock.advance(599)
        assert await app.expire() == 0
        app.clock.advance(1)

        assert await app.expire() == 1

        assert app.uow.store.intents[intent_id].status is IntentStatus.EXPIRED
        assert app.uow.events()[-1] == "approval_expired"
        assert app.notifier.decided == [intent_id]
        assert await app.expire() == 0

    async def test_unused_approved_intent_expires_with_token(self, app: App) -> None:
        await approved(app)
        app.clock.advance(120)

        assert await app.expire() == 1

        token = next(iter(app.uow.store.tokens.values()))
        assert token.status is TokenStatus.EXPIRED
        record = app.uow.store.audit[-1].event
        assert str(record.event) == "intent_expired"
        assert record.data == {"reason": "token_expired", "jti": token.jti}

    async def test_executed_intent_is_left_alone(self, app: App) -> None:
        intent_id, token = await approved(app)
        await app.execute(AGENT, ExecuteCommand(intent_id, token, "bank.transfer", TRANSFER))
        app.clock.advance(3600)
        assert await app.expire() == 0
        assert app.uow.store.intents[intent_id].status is IntentStatus.EXECUTED

    async def test_one_batch_per_call(self, app: App) -> None:
        for _ in range(3):
            await self.pending(app)
        app.clock.advance(600)
        assert [await app.expire() for _ in range(3)] == [2, 1, 0]

    async def test_intent_expired_meanwhile_is_skipped(
        self, app: App, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        intent_id = await self.pending(app)
        app.clock.advance(600)
        sweep = app.expire._expire

        async def decided_first(candidate: str) -> Intent | None:
            # Между выборкой и собственной транзакцией очистки запоздалое решение переводит
            # заявку в expired через decide.
            with pytest.raises(InvalidStateError):
                await app.reject(candidate, by="web:admin")
            return await sweep(candidate)

        monkeypatch.setattr(app.expire, "_expire", decided_first)
        assert await app.expire() == 0
        assert app.uow.events().count("approval_expired") == 1
        assert app.notifier.decided == [intent_id]

    async def test_notifier_failure_keeps_the_expiry(self, app: App) -> None:
        intent_id = await self.pending(app)
        app.notifier.fail = True
        app.clock.advance(600)
        assert await app.expire() == 1
        assert app.uow.store.intents[intent_id].status is IntentStatus.EXPIRED


class TestAuth:
    def test_agent_keys(self) -> None:
        keys = parse_agent_keys(" agent-demo-key , ops:ops-key ,, ")
        assert keys == {"agent-demo-key": "demo-agent", "ops-key": "ops"}
        auth = AgentAuthenticator(keys)
        assert auth.authenticate("ops-key") == "ops"
        assert auth.authenticate("ops-key ") is None
        assert auth.authenticate(None) is None
        assert auth.authenticate("") is None

    def test_admin_key(self) -> None:
        auth = AdminAuthenticator("admin-key")
        assert auth.authenticate("admin-key")
        for wrong in (None, "", "admin-ke", "admin-key "):
            assert not auth.authenticate(wrong)
        assert "admin-key" not in repr(vars(auth))
        with pytest.raises(ValueError, match="empty"):
            AdminAuthenticator("")

    def test_keys_are_kept_as_digests(self) -> None:
        auth = AgentAuthenticator({"secret-key": "ops", "other-key": "demo-agent"})
        assert "secret-key" not in repr(vars(auth))
        assert auth.authenticate("other-key") == "demo-agent"
        for near_miss in ("secret-ke", "secret-key2", "SECRET-KEY"):
            assert auth.authenticate(near_miss) is None

    @pytest.mark.parametrize("raw", ["ops:", ":key", "a:k,b:k"])
    def test_malformed_agent_keys(self, raw: str) -> None:
        with pytest.raises(ValueError, match="AGENT_API_KEYS"):
            parse_agent_keys(raw)

    def test_malformed_entry_error_hides_the_key(self) -> None:
        with pytest.raises(ValueError, match=r"entry #2$") as raised:
            parse_agent_keys("ops:ok-key, :SECRET-KEY")
        assert "SECRET" not in str(raised.value)


def test_every_error_code_has_http_status() -> None:
    assert set(STATUS) == set(ErrorCode)
