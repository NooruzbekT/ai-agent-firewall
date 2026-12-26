from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest

from aff.gateway.domain.connectors import (
    CONNECTOR_UNAVAILABLE,
    INVALID_PATH_VALUE,
    STATE_CHANGED,
    ActionSpec,
    ExecutionOutcome,
)
from aff.gateway.domain.errors import ConnectorUnavailableError
from aff.gateway.domain.ports.connector import DemoControls, ResourceReader, SecurityEventSource
from aff.gateway.infrastructure.connectors.factory import (
    ClosableConnector,
    ConnectorOptions,
    build_connector,
)
from aff.gateway.infrastructure.connectors.manifest import ConnectorManifest, load_manifest
from aff.shared.jsontypes import JsonObject
from tests.support.mocks import MockService, ServiceFactory, client_for

CONNECTORS_DIR = Path(__file__).parents[3] / "config" / "connectors"


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    write_action: str
    write_params: JsonObject
    irreversible_action: str
    irreversible_params: JsonObject
    state_path: str
    escape_action: str
    escape_field: str
    resource: str
    # PATCH после операции; задан только там, где компенсация условная.
    later_change: tuple[str, JsonObject] | None = None


CASES = {
    "bank": Case(
        name="bank",
        write_action="transfer",
        write_params={
            "from_account": "ACC-1001",
            "to_account": "ACC-1002",
            "amount": Decimal("250.00"),
        },
        irreversible_action="close_account",
        irreversible_params={"account": "ACC-1003"},
        state_path="/accounts",
        escape_action="close_account",
        escape_field="account",
        resource="accounts",
    ),
    "crm": Case(
        name="crm",
        write_action="update_customer",
        write_params={"customer_id": "CUS-1002", "tier": "gold", "email": "t.bekov@example.test"},
        irreversible_action="export_customers",
        irreversible_params={"destination": "s3://reports", "fields": ["id", "email"]},
        state_path="/customers?include_deleted=true",
        escape_action="delete_customer",
        escape_field="customer_id",
        resource="customers",
        later_change=("/customers/CUS-1002", {"email": "later@example.test"}),
    ),
}

type ConnectorFactory = Callable[..., ClosableConnector]


@pytest.fixture(params=sorted(CASES))
def case(request: pytest.FixtureRequest) -> Case:
    return CASES[str(request.param)]


@pytest.fixture
def manifest(case: Case) -> ConnectorManifest:
    return load_manifest(CONNECTORS_DIR / f"{case.name}.yaml")


@pytest.fixture
def service(case: Case, make_service: ServiceFactory) -> MockService:
    return make_service(case.name)


@pytest.fixture
async def make_connector(
    manifest: ConnectorManifest, service: MockService
) -> AsyncIterator[ConnectorFactory]:
    created: list[ClosableConnector] = []

    def make(
        *,
        api_key: str | None = None,
        timeout: float = 5.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> ClosableConnector:
        env = {
            manifest.base_url_env: service.base_url,
            manifest.auth.secret_env: api_key or service.api_key,
        }
        options = ConnectorOptions(
            timeout_seconds=timeout,
            transports={manifest.name: transport or service.transport()},
        )
        connector = build_connector(manifest, env, options)
        created.append(connector)
        return connector

    yield make
    for connector in created:
        await connector.aclose()


@pytest.fixture
def connector(make_connector: ConnectorFactory) -> ClosableConnector:
    return make_connector()


@pytest.fixture
async def admin(service: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(service) as client:
        yield client


def spec_of(manifest: ConnectorManifest, action: str) -> ActionSpec:
    return next(s for s in manifest.specs if s.name.action == action)


def refused_transport() -> httpx2.MockTransport:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    return httpx2.MockTransport(handler)


class ReadsRefused(httpx2.AsyncBaseTransport):
    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self.inner = inner

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            raise httpx2.ConnectError("connection refused", request=request)
        return await self.inner.handle_async_request(request)


async def state(admin: httpx2.AsyncClient, case: Case) -> object:
    items = (await admin.get(case.state_path)).json()["items"]
    for item in items:
        item.pop("updated_at", None)
    return items


async def chaos(admin: httpx2.AsyncClient, mode: str) -> None:
    assert (await admin.post("/_chaos", json={"mode": mode})).status_code == 200


def test_actions_and_optional_ports(connector: ClosableConnector, case: Case) -> None:
    assert isinstance(connector, SecurityEventSource)
    assert isinstance(connector, DemoControls)
    names = {s.name.action for s in connector.actions()}
    assert {case.write_action, case.irreversible_action} <= names
    assert all(s.connector == case.name for s in connector.actions())


class TestSimulate:
    @pytest.mark.parametrize("kind", ["write", "irreversible"])
    async def test_has_effects_and_no_side_effects(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
        kind: str,
    ) -> None:
        action, params = (
            (case.write_action, case.write_params)
            if kind == "write"
            else (case.irreversible_action, case.irreversible_params)
        )
        before = await state(admin, case)
        result = await connector.simulate(spec_of(manifest, action), params)
        assert result.ok
        assert result.would_succeed
        assert result.diff
        assert await state(admin, case) == before

    @pytest.mark.parametrize("mode", ["error_500"])
    async def test_upstream_failure_fails_closed(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
        mode: str,
    ) -> None:
        await chaos(admin, mode)
        result = await connector.simulate(spec_of(manifest, case.write_action), case.write_params)
        assert not result.ok
        assert not result.would_succeed

    async def test_timeout_fails_closed(
        self,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        await chaos(admin, "timeout")
        connector = make_connector(timeout=0.05)
        result = await connector.simulate(spec_of(manifest, case.write_action), case.write_params)
        assert not result.ok
        assert result.error == "simulation_timeout"

    async def test_unreachable_fails_closed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest, case: Case
    ) -> None:
        connector = make_connector(transport=refused_transport())
        result = await connector.simulate(spec_of(manifest, case.write_action), case.write_params)
        assert not result.ok
        assert result.error == "connector_unavailable"

    async def test_rejected_gateway_credentials_fail_closed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest, case: Case
    ) -> None:
        connector = make_connector(api_key="wrong")
        result = await connector.simulate(spec_of(manifest, case.write_action), case.write_params)
        assert not result.ok

    async def test_path_parameters_cannot_escape(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        await chaos(admin, "slow")
        spec = spec_of(manifest, case.escape_action)
        for value in ("..", ".", "../_reset", "a/b", "a\\b", "%2e%2e", "a?b", "a#b", "a\x00b"):
            result = await connector.simulate(spec, {case.escape_field: value})
            assert result.ok
            assert not result.would_succeed
            assert result.error == INVALID_PATH_VALUE
            executed = await connector.execute(spec, {case.escape_field: value}, "int_escape")
            assert executed.outcome is ExecutionOutcome.FAILED
            assert executed.error == INVALID_PATH_VALUE
        assert (await admin.get("/_chaos")).json() == {"mode": "slow"}


class TestExecute:
    async def test_execute_then_compensate_restores_state(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        spec = spec_of(manifest, case.write_action)
        before = await state(admin, case)

        result = await connector.execute(spec, case.write_params, "int_1")
        assert result.outcome is ExecutionOutcome.SUCCEEDED
        assert await state(admin, case) != before

        compensation = await connector.compensate(spec, case.write_params, result)
        assert compensation.succeeded
        assert compensation.before != compensation.after
        assert await state(admin, case) == before

    async def test_unconditional_compensation_does_not_depend_on_reads(
        self,
        connector: ClosableConnector,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        service: MockService,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        if case.later_change is not None:
            pytest.skip("compensation is conditional")
        spec = spec_of(manifest, case.write_action)
        before = await state(admin, case)
        result = await connector.execute(spec, case.write_params, "int_1")

        blind = make_connector(transport=ReadsRefused(service.transport()))
        compensation = await blind.compensate(spec, case.write_params, result)

        assert compensation.succeeded
        assert compensation.before == compensation.after == {}
        assert await state(admin, case) == before

    async def test_conditional_compensation_is_not_sent_blind(
        self,
        connector: ClosableConnector,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        service: MockService,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        if case.later_change is None:
            pytest.skip("compensation is unconditional")
        spec = spec_of(manifest, case.write_action)
        result = await connector.execute(spec, case.write_params, "int_1")
        written = await state(admin, case)

        blind = make_connector(transport=ReadsRefused(service.transport()))
        compensation = await blind.compensate(spec, case.write_params, result)

        assert not compensation.succeeded
        assert compensation.error == CONNECTOR_UNAVAILABLE
        assert await state(admin, case) == written

    async def test_compensation_keeps_later_change(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        if case.later_change is None:
            pytest.skip("compensation is unconditional")
        spec = spec_of(manifest, case.write_action)
        result = await connector.execute(spec, case.write_params, "int_1")
        path, body = case.later_change
        assert (await admin.patch(path, json=body)).is_success
        changed = await state(admin, case)

        compensation = await connector.compensate(spec, case.write_params, result)

        assert not compensation.succeeded
        assert compensation.error == STATE_CHANGED
        assert await state(admin, case) == changed

    async def test_same_key_executes_once(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        spec = spec_of(manifest, case.write_action)
        first = await connector.execute(spec, case.write_params, "int_1")
        after_first = await state(admin, case)
        second = await connector.execute(spec, case.write_params, "int_1")
        assert second.outcome is ExecutionOutcome.SUCCEEDED
        assert second.data == first.data
        assert await state(admin, case) == after_first

    async def test_upstream_500_is_unknown(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        await chaos(admin, "error_500")
        spec = spec_of(manifest, case.write_action)
        result = await connector.execute(spec, case.write_params, "int_1")
        assert result.outcome is ExecutionOutcome.UNKNOWN

    @pytest.mark.parametrize(
        ("status", "code", "refused"),
        [
            (307, "http_307", False),
            (409, "account_closed", False),
            (409, "idempotency_key_in_use", True),
        ],
    )
    async def test_refusal_of_the_target(
        self,
        make_connector: ConnectorFactory,
        manifest: ConnectorManifest,
        case: Case,
        status: int,
        code: str,
        refused: bool,
    ) -> None:
        reply = httpx2.Response(status, json={"error": {"code": code}})
        connector = make_connector(transport=httpx2.MockTransport(lambda _: reply))
        spec = spec_of(manifest, case.write_action)
        result = await connector.execute(spec, case.write_params, "int_1")
        assert result.outcome is ExecutionOutcome.FAILED
        assert (result.error, result.refused) == (code, refused)

    async def test_unreachable_is_failed(
        self, make_connector: ConnectorFactory, manifest: ConnectorManifest, case: Case
    ) -> None:
        connector = make_connector(transport=refused_transport())
        spec = spec_of(manifest, case.write_action)
        result = await connector.execute(spec, case.write_params, "int_1")
        assert result.outcome is ExecutionOutcome.FAILED
        assert result.error == "connector_unavailable"

    async def test_compensation_failure_is_reported_and_retry_is_safe(
        self,
        connector: ClosableConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        spec = spec_of(manifest, case.write_action)
        before = await state(admin, case)
        result = await connector.execute(spec, case.write_params, "int_1")
        await chaos(admin, "fail_compensation")

        failed = await connector.compensate(spec, case.write_params, result)
        assert not failed.succeeded
        assert failed.error

        await chaos(admin, "none")
        assert (await connector.compensate(spec, case.write_params, result)).succeeded
        assert (await connector.compensate(spec, case.write_params, result)).succeeded
        assert await state(admin, case) == before


class TestOperational:
    async def test_health(self, make_connector: ConnectorFactory) -> None:
        assert await make_connector().health()
        assert not await make_connector(transport=refused_transport()).health()

    async def test_security_events(
        self, connector: ClosableConnector, service: MockService, case: Case
    ) -> None:
        assert isinstance(connector, SecurityEventSource)
        async with client_for(service, auth=False) as anon:
            await anon.get(case.state_path)
        events = await connector.fetch_security_events(None)
        assert [(e.connector, e.reason) for e in events] == [(case.name, "missing_api_key")]

    async def test_demo_controls(
        self, connector: ClosableConnector, admin: httpx2.AsyncClient
    ) -> None:
        assert isinstance(connector, DemoControls)
        await connector.set_chaos("slow")
        assert (await admin.get("/_chaos")).json() == {"mode": "slow"}
        assert await connector.chaos_mode() == "slow"
        await connector.reset()
        assert (await admin.get("/_chaos")).json() == {"mode": "none"}

    async def test_resources(
        self,
        connector: ClosableConnector,
        make_connector: ConnectorFactory,
        admin: httpx2.AsyncClient,
        case: Case,
    ) -> None:
        assert isinstance(connector, ResourceReader)
        assert tuple(r.name for r in connector.resources()) == (case.resource,)
        data = await connector.read_resource(case.resource)
        listed = (await admin.get(f"/{case.resource}")).json()
        assert data == listed
        assert data["items"]
        with pytest.raises(ValueError, match="unknown resource"):
            await connector.read_resource("secrets")
        unreachable = make_connector(transport=refused_transport())
        assert isinstance(unreachable, ResourceReader)
        with pytest.raises(ConnectorUnavailableError):
            await unreachable.read_resource(case.resource)
