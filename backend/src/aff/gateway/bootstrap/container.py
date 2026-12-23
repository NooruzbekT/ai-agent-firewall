from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta

import httpx2
from aiogram import Bot
from aiogram.client.session.base import BaseSession

from aff.gateway.application.admin.connectors import ListConnectors
from aff.gateway.application.admin.demo import DemoControl
from aff.gateway.application.admin.policies import PolicyAdmin
from aff.gateway.application.admin.queries import AdminQueries
from aff.gateway.application.admin.summary import GetSummary
from aff.gateway.application.audit import AuditWriter
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.auth import (
    AdminAuthenticator,
    AgentAuthenticator,
    RecordAgentRequest,
    RecordAuthFailure,
)
from aff.gateway.application.catalog import ActionCatalog
from aff.gateway.application.intents.cancel import CancelIntent
from aff.gateway.application.intents.decide import ApproveIntent, RejectIntent
from aff.gateway.application.intents.execute import ExecuteIntent
from aff.gateway.application.intents.expire import ExpireStaleIntents
from aff.gateway.application.intents.get import GetIntent
from aff.gateway.application.intents.preview import PreviewIntent
from aff.gateway.application.intents.revoke import RevokeIntent
from aff.gateway.application.operations.reconcile import ReconcileOperation, ReconcileOperations
from aff.gateway.application.operations.rollback import RollbackOperation
from aff.gateway.application.policies import PolicyHolder, policy_warnings
from aff.gateway.application.reads.read_resource import ReadResource
from aff.gateway.application.security_events import RecentBypassAttempts, SyncSecurityEvents
from aff.gateway.application.taint import SessionTaint
from aff.gateway.application.tokens import TokenService
from aff.gateway.bootstrap.settings import GatewaySettings
from aff.gateway.domain.ports.notifier import ApprovalNotifier
from aff.gateway.domain.ports.system import Clock, IdGenerator
from aff.gateway.domain.services.audit_chain import AuditChain
from aff.gateway.infrastructure.audit_anchors import FileAuditAnchorStore
from aff.gateway.infrastructure.background.scheduler import PeriodicJob, Scheduler
from aff.gateway.infrastructure.connectors.factory import (
    ClosableConnector,
    ConnectorOptions,
    build_connector,
)
from aff.gateway.infrastructure.connectors.manifest import load_manifests
from aff.gateway.infrastructure.connectors.registry import InMemoryConnectorRegistry
from aff.gateway.infrastructure.connectors.schema_builder import PydanticParamsValidator
from aff.gateway.infrastructure.db.migrate import upgrade
from aff.gateway.infrastructure.db.session import create_engine, session_factory
from aff.gateway.infrastructure.db.telegram_messages import SqlTelegramMessages
from aff.gateway.infrastructure.db.uow import SqlUnitOfWorkFactory
from aff.gateway.infrastructure.notifications.null_notifier import NullNotifier
from aff.gateway.infrastructure.notifications.telegram.bot import (
    TelegramBotRunner,
    TelegramDecisions,
    build_dispatcher,
    create_bot,
)
from aff.gateway.infrastructure.notifications.telegram.notifier import TelegramNotifier
from aff.gateway.infrastructure.policies.yaml_source import YamlPolicySource
from aff.gateway.infrastructure.security.hmac_token_signer import HmacTokenSigner
from aff.gateway.infrastructure.system import SystemClock, UlidIdGenerator
from aff.shared.logging import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Overrides:
    """Точки подмены для тестов; в проде не используются."""

    clock: Clock | None = None
    ids: IdGenerator | None = None
    notifier: ApprovalNotifier | None = None
    transports: Mapping[str, httpx2.AsyncBaseTransport] | None = None
    telegram_session: BaseSession | None = None


class Container:
    def __init__(
        self, settings: GatewaySettings, env: Mapping[str, str], overrides: Overrides
    ) -> None:
        self.settings = settings
        self.clock: Clock = overrides.clock or SystemClock()
        self.ids: IdGenerator = overrides.ids or UlidIdGenerator()

        self.engine = create_engine(settings.gateway_database_url)
        self.audit_chain = AuditChain(settings.audit_secret.get_secret_value())
        self.uow = SqlUnitOfWorkFactory(self.engine, self.audit_chain)
        self.audit_integrity = AuditIntegrity(
            uow=self.uow,
            chain=self.audit_chain,
            anchors=FileAuditAnchorStore(settings.audit_anchor_path),
            clock=self.clock,
        )

        token = settings.telegram_bot_token.get_secret_value()
        self.bot: Bot | None = None
        self.telegram_notifier: TelegramNotifier | None = None
        self.notifier: ApprovalNotifier = overrides.notifier or NullNotifier()
        if overrides.notifier is None and token:
            self.bot = create_bot(token, overrides.telegram_session)
            self.telegram_notifier = TelegramNotifier(
                self.bot,
                settings.admin_chat_ids(),
                SqlTelegramMessages(session_factory(self.engine)),
            )
            self.notifier = self.telegram_notifier

        signing = settings.gateway_signing_secret.get_secret_value()
        options = ConnectorOptions(
            timeout_seconds=settings.connector_timeout_seconds,
            signing_secret=signing or None,
            transports=overrides.transports,
            reserved_env=frozenset(name.upper() for name in GatewaySettings.model_fields),
        )
        self.connectors: tuple[ClosableConnector, ...] = tuple(
            build_connector(m, env, options) for m in load_manifests(settings.connectors_dir)
        )
        self.registry = InMemoryConnectorRegistry(self.connectors)
        self.validator = PydanticParamsValidator()
        specs = [spec for c in self.connectors for spec in c.actions()]
        # Иначе модели params строятся лениво: манифест, который pydantic не компилирует,
        # должен падать здесь, а не на первом запросе.
        for spec in specs:
            self.validator.json_schema(spec)

        self.policies = PolicyHolder(YamlPolicySource(settings.policies_path))
        for warning in policy_warnings(self.policies.current, self.registry):
            _log.warning("policy_schema_warning", warning=warning)

        self.signer = HmacTokenSigner(settings.token_secret.get_secret_value())
        self.audit = AuditWriter(self.clock, self.ids)
        self.tokens = TokenService(
            self.signer, self.ids, timedelta(seconds=settings.token_ttl_seconds)
        )

        self.authenticator = AgentAuthenticator(settings.agent_keys())
        self.record_auth_failure = RecordAuthFailure(self.uow, self.audit)
        self.record_agent_request = RecordAgentRequest(self.uow, self.audit)
        self.taint = SessionTaint(
            clock=self.clock, ttl=timedelta(seconds=settings.taint_ttl_seconds)
        )
        self.preview_intent = PreviewIntent(
            uow=self.uow,
            registry=self.registry,
            validator=self.validator,
            policies=self.policies,
            tokens=self.tokens,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
            ids=self.ids,
            approval_ttl=timedelta(seconds=settings.approval_ttl_seconds),
            taint=self.taint,
        )
        self.execute_intent = ExecuteIntent(
            uow=self.uow,
            registry=self.registry,
            validator=self.validator,
            policies=self.policies,
            signer=self.signer,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
            ids=self.ids,
        )
        self.get_intent = GetIntent(
            uow=self.uow,
            registry=self.registry,
            tokens=self.tokens,
            audit=self.audit,
            clock=self.clock,
        )
        self.approve_intent = ApproveIntent(
            uow=self.uow,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
            tokens=self.tokens,
            policies=self.policies,
        )
        self.reject_intent = RejectIntent(
            uow=self.uow, audit=self.audit, notifier=self.notifier, clock=self.clock
        )
        self.catalog = ActionCatalog(
            uow=self.uow, registry=self.registry, validator=self.validator, audit=self.audit
        )
        self.read_resource = ReadResource(
            uow=self.uow,
            registry=self.registry,
            policies=self.policies,
            audit=self.audit,
            taint=self.taint,
        )
        self.expire_intents = ExpireStaleIntents(
            uow=self.uow, audit=self.audit, notifier=self.notifier, clock=self.clock
        )
        self.revoke_intent = RevokeIntent(
            uow=self.uow, audit=self.audit, notifier=self.notifier, clock=self.clock
        )
        self.cancel_intent = CancelIntent(
            uow=self.uow,
            registry=self.registry,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
        )
        self.rollback_operation = RollbackOperation(
            uow=self.uow,
            registry=self.registry,
            audit=self.audit,
            notifier=self.notifier,
            policies=self.policies,
            taint=self.taint,
            clock=self.clock,
        )
        self.reconcile_operations = ReconcileOperations(
            uow=self.uow,
            registry=self.registry,
            audit=self.audit,
            notifier=self.notifier,
            policies=self.policies,
            clock=self.clock,
            stuck_after=timedelta(seconds=settings.reconcile_stuck_after_seconds),
            max_age=timedelta(seconds=settings.reconcile_max_age_seconds),
        )
        self.reconcile_operation = ReconcileOperation(
            uow=self.uow,
            registry=self.registry,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
        )
        alert_every = settings.bypass_alert_interval_seconds
        if isinstance(self.notifier, NullNotifier):
            alert_every = 0
        self.sync_security_events = SyncSecurityEvents(
            uow=self.uow,
            registry=self.registry,
            audit=self.audit,
            notifier=self.notifier,
            clock=self.clock,
            alert_every=timedelta(seconds=alert_every) if alert_every else None,
        )

        self.admin_authenticator = AdminAuthenticator(settings.admin_api_key.get_secret_value())
        self.admin_queries = AdminQueries(uow=self.uow, integrity=self.audit_integrity)
        self.get_summary = GetSummary(
            uow=self.uow, registry=self.registry, integrity=self.audit_integrity, clock=self.clock
        )
        self.list_connectors = ListConnectors(
            registry=self.registry, catalog=self.catalog, demo_mode=settings.demo_mode
        )
        self.demo_control = DemoControl(
            uow=self.uow, audit=self.audit, registry=self.registry, demo_mode=settings.demo_mode
        )
        self.policy_admin = PolicyAdmin(
            holder=self.policies, registry=self.registry, uow=self.uow, audit=self.audit
        )

        self.telegram_bot: TelegramBotRunner | None = None
        if self.bot is not None:
            decisions = TelegramDecisions(
                approve=self.approve_intent,
                reject=self.reject_intent,
                record_auth_failure=self.record_auth_failure,
                recent_bypass=RecentBypassAttempts(self.uow),
                admin_ids=settings.admin_chat_ids(),
            )
            self.telegram_bot = TelegramBotRunner(self.bot, build_dispatcher(decisions))

        self.scheduler = Scheduler(
            [
                PeriodicJob(
                    "expire_intents", settings.expire_interval_seconds, self.expire_intents
                ),
                PeriodicJob(
                    "anchor_audit",
                    settings.audit_anchor_interval_seconds,
                    self.audit_integrity.anchor,
                ),
                PeriodicJob(
                    "reconcile_operations",
                    settings.reconcile_interval_seconds,
                    self.reconcile_operations,
                ),
                PeriodicJob(
                    "sync_security_events",
                    settings.security_events_interval_seconds,
                    self.sync_security_events,
                ),
            ]
            if settings.background_jobs
            else []
        )

    async def startup(self) -> None:
        await asyncio.to_thread(upgrade, self.settings.gateway_database_url)
        await self.audit_integrity.start()
        if self.telegram_notifier is not None:
            self.telegram_notifier.start()
        if self.telegram_bot is not None:
            self.telegram_bot.start()
        self.scheduler.start()

    async def aclose(self) -> None:
        # Сначала источники: фоновые задачи и нажатия кнопок ставят уведомления в очередь.
        await self.scheduler.aclose()
        if self.telegram_bot is not None:
            await self.telegram_bot.aclose()
        if self.telegram_notifier is not None:
            await self.telegram_notifier.aclose()
        if self.bot is not None:
            await self.bot.session.close()
        for connector in self.connectors:
            await connector.aclose()
        await self.engine.dispose()
