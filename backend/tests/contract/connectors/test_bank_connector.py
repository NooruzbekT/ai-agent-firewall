from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest

from aff.gateway.domain.connectors import ActionSpec, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.errors import ConnectorUnavailableError, IrreversibleError
from aff.gateway.domain.ports.connector import DemoControls, SecurityEventSource
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.infrastructure.connectors.auth import build_auth
from aff.gateway.infrastructure.connectors.bank import BankConnector
from aff.gateway.infrastructure.connectors.http import ConnectorHttpClient
from aff.gateway.infrastructure.connectors.manifest import ConnectorManifest, load_manifest
from aff.shared.jsontypes import JsonObject
from tests.support.mocks import SIGNING_SECRET, MockService, ServiceFactory, client_for

MANIFEST = Path(__file__).parents[3] / "config" / "connectors" / "bank.yaml"
TRANSFER: JsonObject = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": Decimal("250.00"),
}

type ConnectorFactory = Callable[..., BankConnector]


@pytest.fixture(scope="module")
def manifest() -> ConnectorManifest:
    return load_manifest(MANIFEST)


def spec_of(manifest: ConnectorManifest, action: str) -> ActionSpec:
    return next(s for s in manifest.specs if s.name.action == action)


@pytest.fixture
async def make_connector(
    manifest: ConnectorManifest, bank: MockService
) -> AsyncIterator[ConnectorFactory]:
    created: list[BankConnector] = []

    def make(
        *,
        api_key: str | None = None,
        signing_secret: str | None = None,
        timeout: float = 5.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> BankConnector:
        client = ConnectorHttpClient(
            bank.base_url,
            build_auth(
                manifest.auth,
                api_key or bank.api_key,
                service=manifest.name,
                signing_secret=signing_secret,
            ),
            timeout_seconds=timeout,
            transport=transport or bank.transport(),
        )
        connector = BankConnector(manifest.specs, client)
        created.append(connector)
        return connector

    yield make
    for connector in created:
        await connector.aclose()


@pytest.fixture
def connector(make_connector: ConnectorFactory) -> BankConnector:
    return make_connector()


@pytest.fixture
async def admin(bank: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(bank) as client:
        yield client


def refused_transport() -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    return httpx2.MockTransport(handler)


async def snapshot(admin: httpx2.AsyncClient) -> object:
    return (await admin.get("/accounts")).json()


def test_implements_optional_ports(connector: BankConnector) -> None:
    assert isinstance(connector, SecurityEventSource)
    assert isinstance(connector, DemoControls)
    assert {str(s.name) for s in connector.actions()} == {
        "bank.transfer",
        "bank.set_daily_limit",
        "bank.close_account",
    }


def test_rejects_unsupported_actions(manifest: ConnectorManifest) -> None:
    spec = spec_of(manifest, "transfer")
    foreign = replace(spec, name=ActionName("bank", "wire_abroad"))
    with pytest.raises(ValueError, match="wire_abroad"):
        BankConnector((foreign,), ConnectorHttpClient("http://x", httpx2.Auth()))


class TestSimulate:
    async def test_transfer_has_effects_and_no_side_effects(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        before = await snapshot(admin)
        result = await connector.simulate(spec_of(manifest, "transfer"), TRANSFER)

        assert result.ok
        assert result.would_succeed
        diff = {item.path: (item.before, item.after) for item in result.diff}
        assert diff["ACC-1001.balance"] == ("50000.00", "49750.00")
        assert diff["ACC-1002.balance"] == ("20000.00", "20250.00")
        assert await snapshot(admin) == before

    async def test_business_failure_is_not_a_shadow_failure(
        self, connector: BankConnector, manifest: ConnectorManifest
    ) -> None:
        params = {**TRANSFER, "from_account": "ACC-1003", "amount": Decimal("6000.00")}
        result = await connector.simulate(spec_of(manifest, "transfer"), params)
        assert result.ok
        assert not result.would_succeed
        assert result.error == "insufficient_funds"

    @pytest.mark.parametrize("action", ["set_daily_limit", "close_account"])
    async def test_other_actions_have_no_side_effects(
        self,
        connector: BankConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        action: str,
    ) -> None:
        before = await snapshot(admin)
        params: JsonObject = {"account": "ACC-1003", "limit": Decimal("9000.00")}
        if action == "close_account":
            params = {"account": "ACC-1003"}
        result = await connector.simulate(spec_of(manifest, action), params)
        assert result.ok
        assert result.would_succeed
        assert result.diff
        assert await snapshot(admin) == before

    async def test_upstream_500_fails_closed(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        await admin.post("/_chaos", json={"mode": "error_500"})
        result = await connector.simulate(spec_of(manifest, "transfer"), TRANSFER)
        assert not result.ok
        assert not result.would_succeed

    async def test_timeout_fails_closed(
        self,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
    ) -> None:
        await admin.post("/_chaos", json={"mode": "timeout"})
        connector = make_connector(timeout=0.05)
        result = await connector.simulate(spec_of(manifest, "transfer"), TRANSFER)
        assert not result.ok
        assert result.error == "simulation_timeout"

    async def test_unreachable_fails_closed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest
    ) -> None:
        connector = make_connector(transport=refused_transport())
        result = await connector.simulate(spec_of(manifest, "transfer"), TRANSFER)
        assert not result.ok
        assert result.error == "connector_unavailable"

    async def test_rejected_gateway_credentials_fail_closed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest
    ) -> None:
        connector = make_connector(api_key="wrong")
        result = await connector.simulate(spec_of(manifest, "transfer"), TRANSFER)
        assert not result.ok

    async def test_path_parameters_cannot_escape(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        await admin.post("/_chaos", json={"mode": "slow"})
        for account in ("..", "../_reset", "../../_chaos"):
            result = await connector.simulate(
                spec_of(manifest, "close_account"), {"account": account}
            )
            assert result.ok
            assert not result.would_succeed
        assert (await admin.get("/_chaos")).json() == {"mode": "slow"}


class TestExecute:
    async def test_transfer_then_compensate_restores_state(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        spec = spec_of(manifest, "transfer")
        before = await snapshot(admin)

        result = await connector.execute(spec, TRANSFER, "int_1")
        assert result.outcome is ExecutionOutcome.SUCCEEDED
        assert result.external_ref is not None
        assert result.compensation_data["transfer_id"] == result.external_ref
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "49750.00"

        compensation = await connector.compensate(spec, TRANSFER, result)
        assert compensation.succeeded
        assert await snapshot(admin) == before

    async def test_limit_then_compensate_restores_state(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        spec = spec_of(manifest, "set_daily_limit")
        params: JsonObject = {"account": "ACC-1002", "limit": Decimal("8000.00")}

        result = await connector.execute(spec, params, "int_2")
        assert result.outcome is ExecutionOutcome.SUCCEEDED
        assert result.compensation_data["previous_limit"] == "5000.00"

        compensation = await connector.compensate(spec, params, result)
        assert compensation.succeeded
        account = (await admin.get("/accounts/ACC-1002")).json()
        assert account["daily_limit"] == "5000.00"

    async def test_same_key_executes_once(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        spec = spec_of(manifest, "transfer")
        first = await connector.execute(spec, TRANSFER, "int_1")
        second = await connector.execute(spec, TRANSFER, "int_1")
        assert first.external_ref == second.external_ref
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "49750.00"

    async def test_business_rejection_is_failed(
        self, connector: BankConnector, manifest: ConnectorManifest
    ) -> None:
        params = {**TRANSFER, "from_account": "ACC-1003", "amount": Decimal("6000.00")}
        result = await connector.execute(spec_of(manifest, "transfer"), params, "int_1")
        assert result.outcome is ExecutionOutcome.FAILED
        assert result.error == "insufficient_funds"

    async def test_upstream_500_is_unknown(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        await admin.post("/_chaos", json={"mode": "error_500"})
        result = await connector.execute(spec_of(manifest, "transfer"), TRANSFER, "int_1")
        assert result.outcome is ExecutionOutcome.UNKNOWN

    async def test_timeout_is_unknown(
        self,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
    ) -> None:
        await admin.post("/_chaos", json={"mode": "timeout"})
        connector = make_connector(timeout=0.1)
        result = await connector.execute(spec_of(manifest, "transfer"), TRANSFER, "int_1")
        assert result.outcome is ExecutionOutcome.UNKNOWN
        await admin.post("/_chaos", json={"mode": "none"})
        # Перевод прошёл до таймаута; повтор с тем же ключом вернёт его результат.
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "49750.00"
        retried = await connector.execute(spec_of(manifest, "transfer"), TRANSFER, "int_1")
        assert retried.outcome is ExecutionOutcome.SUCCEEDED

    async def test_unreachable_is_failed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest
    ) -> None:
        connector = make_connector(transport=refused_transport())
        result = await connector.execute(spec_of(manifest, "transfer"), TRANSFER, "int_1")
        assert result.outcome is ExecutionOutcome.FAILED
        assert result.error == "connector_unavailable"

    async def test_unknown_then_retry_with_same_key_succeeds(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        spec = spec_of(manifest, "transfer")
        await admin.post("/_chaos", json={"mode": "error_500"})
        assert (
            await connector.execute(spec, TRANSFER, "int_1")
        ).outcome is ExecutionOutcome.UNKNOWN
        await admin.post("/_chaos", json={"mode": "none"})
        retried = await connector.execute(spec, TRANSFER, "int_1")
        assert retried.outcome is ExecutionOutcome.SUCCEEDED
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "49750.00"


class TestCompensate:
    async def test_irreversible_action_refuses(
        self, connector: BankConnector, manifest: ConnectorManifest
    ) -> None:
        spec = spec_of(manifest, "close_account")
        params: JsonObject = {"account": "ACC-1003"}
        result = await connector.execute(spec, params, "int_1")
        with pytest.raises(IrreversibleError):
            await connector.compensate(spec, params, result)

    async def test_failure_is_reported_and_retry_is_safe(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        spec = spec_of(manifest, "transfer")
        result = await connector.execute(spec, TRANSFER, "int_1")
        await admin.post("/_chaos", json={"mode": "fail_compensation"})

        failed = await connector.compensate(spec, TRANSFER, result)
        assert not failed.succeeded
        assert failed.error

        await admin.post("/_chaos", json={"mode": "none"})
        assert (await connector.compensate(spec, TRANSFER, result)).succeeded
        assert (await connector.compensate(spec, TRANSFER, result)).succeeded
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "50000.00"

    async def test_missing_compensation_data(
        self, connector: BankConnector, manifest: ConnectorManifest
    ) -> None:
        empty = ExecutionResult(ExecutionOutcome.SUCCEEDED)
        result = await connector.compensate(spec_of(manifest, "transfer"), TRANSFER, empty)
        assert not result.succeeded
        assert result.error == "missing_compensation_data"


class TestOperational:
    async def test_health(self, make_connector: ConnectorFactory) -> None:
        assert await make_connector().health()
        assert not await make_connector(transport=refused_transport()).health()

    async def test_read_state(self, connector: BankConnector, manifest: ConnectorManifest) -> None:
        state = await connector.read_state(spec_of(manifest, "transfer"), TRANSFER)
        assert set(state) == {"ACC-1001", "ACC-1002"}

    async def test_read_state_unreachable(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest
    ) -> None:
        connector = make_connector(transport=refused_transport())
        with pytest.raises(ConnectorUnavailableError):
            await connector.read_state(spec_of(manifest, "transfer"), TRANSFER)

    async def test_security_events(self, connector: BankConnector, bank: MockService) -> None:
        async with client_for(bank, auth=False) as anon:
            await anon.get("/accounts")
            await anon.get("/accounts", headers={"Authorization": "Bearer nope"})

        events = await connector.fetch_security_events(None)
        assert [(e.connector, e.reason) for e in events] == [
            ("bank", "missing_api_key"),
            ("bank", "invalid_api_key"),
        ]
        assert await connector.fetch_security_events(events[-1].id) == ()

    async def test_demo_controls(
        self, connector: BankConnector, manifest: ConnectorManifest, admin: httpx2.AsyncClient
    ) -> None:
        await connector.execute(spec_of(manifest, "transfer"), TRANSFER, "int_1")
        await connector.set_chaos("slow")
        assert (await admin.get("/_chaos")).json() == {"mode": "slow"}
        await connector.reset()
        assert (await admin.get("/_chaos")).json() == {"mode": "none"}
        assert (await admin.get("/accounts/ACC-1001")).json()["balance"] == "50000.00"

    async def test_works_with_gateway_signature(
        self, make_service: ServiceFactory, manifest: ConnectorManifest
    ) -> None:
        bank = make_service("bank", require_signature=True)
        client = ConnectorHttpClient(
            bank.base_url,
            build_auth(
                manifest.auth, bank.api_key, service=manifest.name, signing_secret=SIGNING_SECRET
            ),
            transport=bank.transport(),
        )
        connector = BankConnector(manifest.specs, client)
        try:
            spec = spec_of(manifest, "transfer")
            assert (await connector.simulate(spec, TRANSFER)).would_succeed
            result = await connector.execute(spec, TRANSFER, "int_1")
            assert result.outcome is ExecutionOutcome.SUCCEEDED
            assert (await connector.compensate(spec, TRANSFER, result)).succeeded
        finally:
            await connector.aclose()
