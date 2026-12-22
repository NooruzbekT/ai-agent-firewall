from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest

from aff.gateway.domain.connectors import ActionSpec, ExecutionOutcome, ExecutionResult
from aff.gateway.domain.errors import IrreversibleError
from aff.gateway.domain.ports.connector import DemoControls, SecurityEventSource
from aff.gateway.infrastructure.connectors.factory import ConnectorOptions, build_connector
from aff.gateway.infrastructure.connectors.generic_http import (
    DemoGenericHttpConnector,
    GenericHttpConnector,
)
from aff.gateway.infrastructure.connectors.http import ConnectorHttpClient
from aff.gateway.infrastructure.connectors.manifest import (
    ConnectorManifest,
    ManifestError,
    load_manifest,
)
from aff.shared.jsontypes import JsonObject
from tests.support.mocks import SIGNING_SECRET, MockService, ServiceFactory, client_for

CONNECTORS_DIR = Path(__file__).parents[3] / "config" / "connectors"


@pytest.fixture(scope="module")
def manifest() -> ConnectorManifest:
    return load_manifest(CONNECTORS_DIR / "crm.yaml")


def spec_of(manifest: ConnectorManifest, action: str) -> ActionSpec:
    return next(s for s in manifest.specs if s.name.action == action)


def env_for(manifest: ConnectorManifest, service: MockService) -> dict[str, str]:
    return {manifest.base_url_env: service.base_url, manifest.auth.secret_env: service.api_key}


@pytest.fixture
async def connector(
    manifest: ConnectorManifest, crm: MockService
) -> AsyncIterator[GenericHttpConnector]:
    options = ConnectorOptions(transports={"crm": crm.transport()})
    built = build_connector(manifest, env_for(manifest, crm), options)
    assert isinstance(built, DemoGenericHttpConnector)
    yield built
    await built.aclose()


@pytest.fixture
async def admin(crm: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(crm) as client:
        yield client


def diff_of(items: object) -> dict[str, tuple[object, object]]:
    assert isinstance(items, tuple)
    return {item.path: (item.before, item.after) for item in items}


class TestSimulate:
    async def test_update_merges_given_fields(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        params: JsonObject = {"customer_id": "CUS-1002", "tier": "gold"}
        result = await connector.simulate(spec_of(manifest, "update_customer"), params)
        assert result.would_succeed
        assert diff_of(result.diff) == {"CUS-1002.tier": ("standard", "gold")}

    async def test_update_without_changes_would_not_succeed(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        params: JsonObject = {"customer_id": "CUS-1002"}
        result = await connector.simulate(spec_of(manifest, "update_customer"), params)
        assert result.ok
        assert not result.would_succeed
        assert result.error == "nothing_to_update"

    async def test_unknown_customer_would_not_succeed(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        params: JsonObject = {"customer_id": "CUS-9999", "tier": "gold"}
        result = await connector.simulate(spec_of(manifest, "update_customer"), params)
        assert result.ok
        assert not result.would_succeed
        assert result.error == "customer_not_found"

    async def test_delete_marks_deleted(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        params: JsonObject = {"customer_id": "CUS-1001"}
        result = await connector.simulate(spec_of(manifest, "delete_customer"), params)
        assert diff_of(result.diff) == {"CUS-1001.deleted_at": (None, "<execution time>")}

    async def test_export_summarizes_without_exporting(
        self,
        connector: GenericHttpConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
    ) -> None:
        params: JsonObject = {"destination": "s3://x", "fields": ["id", "email"]}
        result = await connector.simulate(spec_of(manifest, "export_customers"), params)
        assert result.would_succeed
        assert result.before == {}
        assert result.after == {"records": 8, "fields": ["id", "email"], "destination": "s3://x"}
        assert (await admin.get("/exports")).json() == {"items": []}


class TestExecuteAndCompensate:
    async def test_delete_then_restore(
        self,
        connector: GenericHttpConnector,
        manifest: ConnectorManifest,
        admin: httpx2.AsyncClient,
    ) -> None:
        spec = spec_of(manifest, "delete_customer")
        params: JsonObject = {"customer_id": "CUS-1001"}
        result = await connector.execute(spec, params, "int_1")
        assert result.outcome is ExecutionOutcome.SUCCEEDED
        assert (await admin.get("/customers/CUS-1001")).status_code == 404

        compensation = await connector.compensate(spec, params, result)
        assert compensation.succeeded
        assert compensation.before == {}
        assert (await admin.get("/customers/CUS-1001")).status_code == 200

    async def test_update_stores_previous_values(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        params: JsonObject = {"customer_id": "CUS-1002", "phone": "+996 555 999 999"}
        result = await connector.execute(spec_of(manifest, "update_customer"), params, "int_1")
        assert result.compensation_data == {
            "idempotency_key": "int_1",
            "compensation_body": {"phone": "+996 555 010 102"},
        }

    async def test_missing_previous_values(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        execution = ExecutionResult(
            ExecutionOutcome.SUCCEEDED, compensation_data={"idempotency_key": "int_1"}
        )
        params: JsonObject = {"customer_id": "CUS-1002", "tier": "gold"}
        result = await connector.compensate(spec_of(manifest, "update_customer"), params, execution)
        assert not result.succeeded
        assert result.error == "missing_compensation_data"

    async def test_export_is_irreversible(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        spec = spec_of(manifest, "export_customers")
        params: JsonObject = {"destination": "s3://x", "fields": ["id"]}
        result = await connector.execute(spec, params, "int_1")
        assert result.outcome is ExecutionOutcome.SUCCEEDED
        with pytest.raises(IrreversibleError):
            await connector.compensate(spec, params, result)

    async def test_read_state_of_missing_customer_is_empty(
        self, connector: GenericHttpConnector, manifest: ConnectorManifest
    ) -> None:
        spec = spec_of(manifest, "delete_customer")
        assert await connector.read_state(spec, {"customer_id": "CUS-9999"}) == {}

    async def test_works_with_gateway_signature(
        self, make_service: ServiceFactory, manifest: ConnectorManifest
    ) -> None:
        crm = make_service("crm", require_signature=True)
        options = ConnectorOptions(
            signing_secret=SIGNING_SECRET, transports={"crm": crm.transport()}
        )
        connector = build_connector(manifest, env_for(manifest, crm), options)
        try:
            spec = spec_of(manifest, "update_customer")
            params: JsonObject = {"customer_id": "CUS-1002", "tier": "gold"}
            assert (await connector.simulate(spec, params)).would_succeed
            result = await connector.execute(spec, params, "int_1")
            assert result.outcome is ExecutionOutcome.SUCCEEDED
            assert (await connector.compensate(spec, params, result)).succeeded
        finally:
            await connector.aclose()


class TestFactory:
    async def test_without_demo_controls_has_no_mock_routes(
        self, manifest: ConnectorManifest, crm: MockService
    ) -> None:
        plain = replace(manifest, demo_controls=False)
        options = ConnectorOptions(transports={"crm": crm.transport()})
        connector = build_connector(plain, env_for(manifest, crm), options)
        try:
            assert not isinstance(connector, DemoControls)
            assert not isinstance(connector, SecurityEventSource)
        finally:
            await connector.aclose()

    def test_missing_environment(self, manifest: ConnectorManifest) -> None:
        with pytest.raises(ManifestError, match="CRM_API_KEY"):
            build_connector(manifest, {"CRM_BASE_URL": "http://crm"}, ConnectorOptions())

    def test_gateway_secrets_are_off_limits(self, manifest: ConnectorManifest) -> None:
        auth = manifest.auth.model_copy(update={"secret_env": "token_secret"})
        thief = replace(manifest, auth=auth)
        env = {"CRM_BASE_URL": "http://crm", "token_secret": "s"}
        options = ConnectorOptions(reserved_env=frozenset({"TOKEN_SECRET"}))
        with pytest.raises(ManifestError, match="token_secret"):
            build_connector(thief, env, options)

    def test_generic_needs_http_mapping(self, manifest: ConnectorManifest) -> None:
        bare = replace(manifest, name="erp", http={})
        env = {"CRM_BASE_URL": "http://erp", "CRM_API_KEY": "k"}
        with pytest.raises(ManifestError, match="no code connector"):
            build_connector(bare, env, ConnectorOptions())
        with pytest.raises(ValueError, match="no http mapping"):
            GenericHttpConnector(bare, ConnectorHttpClient("http://x", httpx2.Auth()))

    def test_code_connector_rejects_http_mapping(self, manifest: ConnectorManifest) -> None:
        clash = replace(manifest, name="bank")
        env = {"CRM_BASE_URL": "http://bank", "CRM_API_KEY": "k"}
        with pytest.raises(ManifestError, match="must not declare http"):
            build_connector(clash, env, ConnectorOptions())
