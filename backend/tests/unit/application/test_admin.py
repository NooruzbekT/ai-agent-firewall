from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from aff.gateway.application.admin import probe
from aff.gateway.application.admin.connectors import ListConnectors
from aff.gateway.application.admin.demo import DemoControl
from aff.gateway.application.admin.policies import PolicyAdmin
from aff.gateway.application.admin.queries import AdminQueries
from aff.gateway.application.admin.summary import GetSummary
from aff.gateway.application.audit import ADMIN_ACTOR, AuditWriter
from aff.gateway.application.audit_integrity import AuditIntegrity
from aff.gateway.application.catalog import ActionCatalog
from aff.gateway.application.policies import PolicyHolder
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.errors import (
    ConnectorNotFoundError,
    ConnectorUnavailableError,
    DemoModeDisabledError,
    InvalidParamsError,
    InvalidStateError,
    UpstreamError,
)
from aff.gateway.domain.policy.model import Policy, Rule
from aff.gateway.domain.ports.connector import ResourceInfo
from aff.gateway.domain.ports.policy_source import LoadedPolicy
from aff.gateway.domain.value_objects.decision import Effect
from aff.gateway.infrastructure.connectors.manifest import load_manifest
from aff.gateway.infrastructure.connectors.registry import InMemoryConnectorRegistry
from aff.gateway.infrastructure.connectors.schema_builder import PydanticParamsValidator
from aff.mocks.common.settings import MockSettings
from aff.shared.crypto import sha256_hex
from aff.shared.jsontypes import JsonObject
from tests.fakes.connectors import FakeConnector
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.fakes.uow import TEST_AUDIT_CHAIN, InMemoryAnchorStore, InMemoryUnitOfWorkFactory

CONFIG = Path(__file__).parents[3] / "config"


@dataclass
class ReadableConnector(FakeConnector):
    read_error: Exception | None = None
    healthy: bool | Exception = True

    def resources(self) -> Sequence[ResourceInfo]:
        return (ResourceInfo("things", "Вещи"),)

    async def read_resource(self, name: str) -> JsonObject:
        if self.read_error is not None:
            raise self.read_error
        return {"items": [{"id": "T-1"}]}

    async def health(self) -> bool:
        if isinstance(self.healthy, Exception):
            raise self.healthy
        return self.healthy


class SilentConnector(ReadableConnector):
    async def read_resource(self, name: str) -> JsonObject:
        await asyncio.sleep(60)
        return {}


@dataclass
class DemoConnector(FakeConnector):
    modes: list[str] = field(default_factory=list)

    async def set_chaos(self, mode: str) -> None:
        self.modes.append(mode)

    async def chaos_mode(self) -> str:
        return self.modes[-1] if self.modes else "none"

    async def reset(self) -> None:
        self.modes.append("none")


class BrokenReset(DemoConnector):
    async def reset(self) -> None:
        raise ConnectorUnavailableError


def integrity(uow: InMemoryUnitOfWorkFactory) -> AuditIntegrity:
    return AuditIntegrity(
        uow=uow,
        chain=TEST_AUDIT_CHAIN,
        anchors=InMemoryAnchorStore.with_genesis(),
        clock=FixedClock(),
    )


def audit() -> AuditWriter:
    return AuditWriter(FixedClock(), SeqIdGenerator())


class TestDemoControl:
    def control(self, *, demo_mode: bool = True) -> tuple[DemoControl, InMemoryUnitOfWorkFactory]:
        uow = InMemoryUnitOfWorkFactory()
        registry = InMemoryConnectorRegistry(
            [DemoConnector("bank", ()), FakeConnector("plain", ())]
        )
        return DemoControl(uow=uow, audit=audit(), registry=registry, demo_mode=demo_mode), uow

    async def test_chaos_is_audited(self) -> None:
        control, uow = self.control()
        await control.set_chaos("bank", "timeout", by=ADMIN_ACTOR)
        record = uow.store.audit[0].event
        assert (str(record.event), record.actor) == ("chaos_changed", ADMIN_ACTOR)
        assert record.data == {"connector": "bank", "mode": "timeout", "ok": True}

    async def test_refusals(self) -> None:
        control, uow = self.control()
        with pytest.raises(ConnectorNotFoundError):
            await control.set_chaos("ledger", "none", by=ADMIN_ACTOR)
        with pytest.raises(InvalidStateError):
            await control.set_chaos("plain", "none", by=ADMIN_ACTOR)
        disabled, disabled_uow = self.control(demo_mode=False)
        with pytest.raises(DemoModeDisabledError):
            await disabled.set_chaos("bank", "none", by=ADMIN_ACTOR)
        with pytest.raises(DemoModeDisabledError):
            await disabled.reset(by=ADMIN_ACTOR)
        assert uow.events() == []
        assert disabled_uow.store.kv == {}

    async def test_reset_skips_connectors_without_controls(self) -> None:
        control, uow = self.control()
        outcomes = await control.reset(by=ADMIN_ACTOR)
        assert [(o.connector, o.ok) for o in outcomes] == [("bank", True)]
        assert uow.events() == ["demo_reset"]
        assert uow.store.audit[0].event.data["limits_reset"] == ["bank"]
        assert set(uow.store.kv) == {"pending_reset", "spending_reset:bank"}

    async def test_failed_reset_keeps_the_limits(self) -> None:
        uow = InMemoryUnitOfWorkFactory()
        registry = InMemoryConnectorRegistry([BrokenReset("bank", ())])
        control = DemoControl(uow=uow, audit=audit(), registry=registry, demo_mode=True)

        await control.reset(by=ADMIN_ACTOR)

        assert uow.store.audit[0].event.data["limits_reset"] == []
        assert uow.store.kv == {}


class FlakySource:
    def __init__(self) -> None:
        self.error: Exception | None = None
        self.text = "default_effect: deny"

    def load(self) -> LoadedPolicy:
        if self.error is not None:
            raise self.error
        policy = Policy(rules=(Rule(id="r1", action="bank.*", effect=Effect.ALLOW),))
        return LoadedPolicy(policy, self.text)


def policy_admin(source: FlakySource, uow: InMemoryUnitOfWorkFactory) -> PolicyAdmin:
    specs = load_manifest(CONFIG / "connectors" / "bank.yaml").specs
    registry = InMemoryConnectorRegistry([FakeConnector("bank", specs)])
    return PolicyAdmin(holder=PolicyHolder(source, registry, agents=()), uow=uow, audit=audit())


class TestPolicyAdmin:
    @pytest.mark.parametrize("error", [ValueError("bad yaml"), ValueError("cannot read: gone")])
    async def test_failed_reload_keeps_active_policy(self, error: Exception) -> None:
        source, uow = FlakySource(), InMemoryUnitOfWorkFactory()
        admin = policy_admin(source, uow)
        source.error, source.text = error, "changed on disk"

        with pytest.raises(InvalidParamsError) as raised:
            await admin.reload(by=ADMIN_ACTOR)

        assert str(error) in str(raised.value.details["error"])
        active = admin.current()
        assert [r.id for r in active.policy.rules] == ["r1"]
        assert active.raw == "default_effect: deny"
        record = uow.store.audit[0].event
        assert str(record.event) == "policy_reloaded"
        assert record.data["ok"] is False
        assert record.data["sha256"] == sha256_hex("default_effect: deny")

    async def test_reload_records_both_fingerprints(self) -> None:
        source, uow = FlakySource(), InMemoryUnitOfWorkFactory()
        admin = policy_admin(source, uow)
        source.text = "default_effect: require_approval"

        active = await admin.reload(by=ADMIN_ACTOR)

        assert active.sha256 == sha256_hex(source.text)
        data = uow.store.audit[0].event.data
        assert data["sha256"] == active.sha256
        assert data["previous_sha256"] == sha256_hex("default_effect: deny")

    async def test_startup_is_recorded_only_when_the_policy_differs(self) -> None:
        source, uow = FlakySource(), InMemoryUnitOfWorkFactory()
        await policy_admin(source, uow).record_startup()
        await policy_admin(source, uow).record_startup()
        assert uow.events() == ["policy_reloaded"]
        first = uow.store.audit[0].event
        assert (first.actor, first.data["reason"]) == ("gateway", "startup")
        assert first.data["previous_sha256"] is None

        source.text = "edited while the gateway was down"
        await policy_admin(source, uow).record_startup()

        second = uow.store.audit[1].event.data
        assert second["sha256"] == sha256_hex(source.text)
        assert second["previous_sha256"] == first.data["sha256"]

    async def test_startup_after_a_refused_reload_is_compared_with_the_active_policy(self) -> None:
        source, uow = FlakySource(), InMemoryUnitOfWorkFactory()
        admin = policy_admin(source, uow)
        await admin.record_startup()
        source.error = ValueError("bad yaml")
        with pytest.raises(InvalidParamsError):
            await admin.reload(by=ADMIN_ACTOR)
        source.error = None

        await policy_admin(source, uow).record_startup()

        assert len(uow.store.audit) == 2


class TestReads:
    async def test_summary_turns_read_failures_into_codes(self) -> None:
        registry = InMemoryConnectorRegistry(
            [
                ReadableConnector("a", (), read_error=ConnectorUnavailableError()),
                ReadableConnector("b", (), read_error=RuntimeError("bug")),
                ReadableConnector("c", ()),
            ]
        )
        uow = InMemoryUnitOfWorkFactory()
        summary = await GetSummary(
            uow=uow, registry=registry, integrity=integrity(uow), clock=FixedClock()
        )()
        assert [(r.connector, r.error) for r in summary.resources] == [
            ("a", "connector_unavailable"),
            ("b", "error:RuntimeError"),
            ("c", None),
        ]
        assert summary.resources[2].data == {"items": [{"id": "T-1"}]}
        assert summary.audit.valid

    async def test_summary_verifies_the_audit_incrementally(self) -> None:
        uow = InMemoryUnitOfWorkFactory()
        writer = audit()

        async def append(n: int) -> None:
            for _ in range(n):
                async with uow() as tx:
                    await writer.write(tx, AuditEventType.AGENT_REQUEST, actor="agent:x", data={})
                    await tx.commit()

        summary = GetSummary(
            uow=uow,
            registry=InMemoryConnectorRegistry([]),
            integrity=integrity(uow),
            clock=FixedClock(),
        )
        await append(2)
        assert (await summary()).audit.checked == 2

        # Уже проверенные записи не перечитываются: это задача /admin/audit/verify.
        uow.store.audit[0] = replace(uow.store.audit[0], hash="f" * 64)
        await append(1)
        latest = (await summary()).audit
        assert (latest.valid, latest.checked) == (True, 3)
        assert not (await AdminQueries(uow=uow, integrity=integrity(uow)).verify_audit()).valid

        await append(1)
        last = uow.store.audit[3]
        uow.store.audit[3] = replace(last, event=replace(last.event, actor="admin"))
        for _ in range(2):
            broken = (await summary()).audit
            assert (broken.valid, broken.broken_at) == (False, 4)

    def test_slow_target_is_told_from_a_silent_one(self) -> None:
        mock = MockSettings(service="bank", api_key="k", db_path="")
        assert mock.slow_delay_seconds < probe.READ_TIMEOUT < mock.timeout_delay_seconds

    async def test_silent_system_does_not_hold_the_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(probe, "READ_TIMEOUT", 0.05)
        registry = InMemoryConnectorRegistry([SilentConnector("a", ()), ReadableConnector("b", ())])
        uow = InMemoryUnitOfWorkFactory()

        async with asyncio.timeout(2):
            summary = await GetSummary(
                uow=uow, registry=registry, integrity=integrity(uow), clock=FixedClock()
            )()

        assert [(r.connector, r.error) for r in summary.resources] == [
            ("a", "connector_unavailable"),
            ("b", None),
        ]

    @pytest.mark.parametrize(
        ("connector", "error"),
        [
            (ReadableConnector("a", ()), None),
            (ReadableConnector("a", (), healthy=False), "connector_unavailable"),
            (ReadableConnector("a", (), read_error=UpstreamError()), "upstream_error"),
        ],
    )
    async def test_connector_is_healthy_only_when_its_reads_pass(
        self, connector: FakeConnector, error: str | None
    ) -> None:
        registry = InMemoryConnectorRegistry([connector])
        catalog = ActionCatalog(
            uow=InMemoryUnitOfWorkFactory(),
            registry=registry,
            validator=PydanticParamsValidator(),
            audit=audit(),
        )

        (status,) = await ListConnectors(registry=registry, catalog=catalog, demo_mode=True)()

        assert (status.healthy, status.error) == (error is None, error)

    async def test_connector_status_survives_failing_health(self) -> None:
        uow = InMemoryUnitOfWorkFactory()
        registry = InMemoryConnectorRegistry(
            [ReadableConnector("a", (), healthy=RuntimeError("bug")), DemoConnector("d", ())]
        )
        catalog = ActionCatalog(
            uow=uow, registry=registry, validator=PydanticParamsValidator(), audit=audit()
        )
        statuses = await ListConnectors(registry=registry, catalog=catalog, demo_mode=True)()
        assert [(s.name, s.healthy, s.resources) for s in statuses] == [
            ("a", False, (ResourceInfo("things", "Вещи"),)),
            ("d", True, ()),
        ]
        assert [(s.demo_controls, s.chaos_mode) for s in statuses] == [
            (False, None),
            (True, "none"),
        ]
