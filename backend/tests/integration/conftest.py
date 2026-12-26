from __future__ import annotations

import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest
from aiogram.client.session.base import BaseSession
from fastapi import FastAPI
from pydantic import SecretStr

from aff.gateway.bootstrap.app_factory import create_app
from aff.gateway.bootstrap.container import Container, Overrides
from aff.gateway.bootstrap.settings import GatewaySettings
from aff.gateway.domain.entities.audit_event import AuditRecord
from aff.gateway.domain.ports.repositories import AuditFilter
from aff.gateway.infrastructure.connectors.auth import BearerAuth, ChainAuth, HmacGatewaySignature
from tests.fakes.connectors import FakeNotifier
from tests.fakes.system import FixedClock, SeqIdGenerator
from tests.support.mocks import SIGNING_SECRET, MockService, ServiceFactory

CONFIG = Path(__file__).parents[2] / "config"
# Не короче 32 символов: вне DEMO_MODE шлюз коротких секретов не принимает.
AGENT_KEY = "agent-key-0123456789abcdef0123456789"
OTHER_AGENT_KEY = "other-agent-key-0123456789abcdef0123"
ADMIN_KEY = "admin-key-0123456789abcdef0123456789"
AUDIT_SECRET = "test-audit-secret-0123456789abcdef"
TRANSFER: dict[str, Any] = {
    "from_account": "ACC-1001",
    "to_account": "ACC-1002",
    "amount": "250.00",
}


class Plug(httpx2.AsyncBaseTransport):
    """Транспорт мока; отключённый отказывает в соединении, как мёртвый хост."""

    def __init__(self, inner: httpx2.AsyncBaseTransport) -> None:
        self.inner = inner
        self.connected = True
        self.sent: list[str] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not self.connected:
            raise httpx2.ConnectError("connection refused", request=request)
        self.sent.append(request.method)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


@dataclass(slots=True)
class Gateway:
    app: FastAPI
    client: httpx2.AsyncClient
    bank: MockService
    crm: MockService
    clock: FixedClock
    notifier: FakeNotifier
    plugs: dict[str, Plug]
    operator: httpx2.AsyncClient
    policies_path: Path
    startup_seq: int = 0

    @property
    def container(self) -> Container:
        container: Container = self.app.state.container
        return container

    def other_agent(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app),
            base_url="http://gateway",
            headers={"X-Agent-Key": OTHER_AGENT_KEY},
        )

    async def preview(self, action: str, params: dict[str, Any]) -> httpx2.Response:
        return await self.client.post(
            "/v1/intents/preview", json={"action": action, "params": params}
        )

    async def execute(
        self, intent_id: str, token: str | None, action: str, params: dict[str, Any]
    ) -> httpx2.Response:
        body: dict[str, Any] = {"action": action, "params": params}
        if token is not None:
            body["token"] = token
        return await self.client.post(f"/v1/intents/{intent_id}/execute", json=body)

    async def audit(self) -> list[AuditRecord]:
        """Записи после запуска шлюза."""
        return [r for r in await self.journal() if r.seq > self.startup_seq]

    async def journal(self) -> list[AuditRecord]:
        async with self.container.uow() as uow:
            page = await uow.audit.list(AuditFilter(), limit=200)
        return list(reversed(page.items))

    async def events(self, intent_id: str | None = None) -> list[str]:
        return [
            str(r.event.event)
            for r in await self.audit()
            if intent_id is None or r.event.intent_id == intent_id
        ]

    @staticmethod
    def admin(service: MockService) -> httpx2.AsyncClient:
        """Клиент мока с ключом и подписью самого шлюза."""
        auth = ChainAuth(
            BearerAuth(service.api_key), HmacGatewaySignature(SIGNING_SECRET, service=service.name)
        )
        return httpx2.AsyncClient(
            transport=service.transport(), base_url=service.base_url, auth=auth
        )

    async def mock_state(self, service: MockService) -> bytes:
        path = "/accounts" if service.name == "bank" else "/customers?include_deleted=true"
        async with self.admin(service) as admin:
            response = await admin.get(path)
        assert response.status_code == 200, response.text
        return response.content

    async def chaos(self, service: MockService, mode: str) -> None:
        async with self.admin(service) as admin:
            assert (await admin.post("/_chaos", json={"mode": mode})).status_code == 200


type GatewayFactory = Callable[..., Awaitable[Gateway]]


@pytest.fixture
async def make_gateway(
    tmp_path: Path, make_service: ServiceFactory, clock: FixedClock, ids: SeqIdGenerator
) -> AsyncIterator[GatewayFactory]:
    async with AsyncExitStack() as stack:

        async def make(**changes: Any) -> Gateway:
            return await stack.enter_async_context(
                _gateway(tmp_path, make_service, clock, ids, changes)
            )

        yield make


@pytest.fixture
async def gateway(make_gateway: GatewayFactory) -> Gateway:
    return await make_gateway()


@asynccontextmanager
async def _gateway(
    tmp_path: Path,
    make_service: ServiceFactory,
    clock: FixedClock,
    ids: SeqIdGenerator,
    changes: dict[str, Any],
) -> AsyncIterator[Gateway]:
    telegram_session: BaseSession | None = changes.pop("telegram_session", None)
    # Для коннектора не из поставки.
    extra_env: dict[str, str] = changes.pop("extra_env", {})
    extra_transports: dict[str, httpx2.AsyncBaseTransport] = changes.pop("extra_transports", {})
    bank = make_service("bank", require_signature=True)
    crm = make_service("crm", require_signature=True)
    policies_path = tmp_path / "policies.yaml"
    shutil.copyfile(CONFIG / "policies.yaml", policies_path)
    settings = GatewaySettings(
        **{
            "token_secret": SecretStr("test-token-secret-0123456789abcdef"),
            "audit_secret": SecretStr(AUDIT_SECRET),
            "audit_anchor_path": tmp_path / "audit-anchors.log",
            "token_ttl_seconds": 120,
            "approval_ttl_seconds": 600,
            "agent_api_keys": SecretStr(f"demo-agent:{AGENT_KEY},other-agent:{OTHER_AGENT_KEY}"),
            "admin_api_key": SecretStr(ADMIN_KEY),
            "gateway_signing_secret": SecretStr(SIGNING_SECRET),
            "gateway_database_url": f"sqlite+aiosqlite:///{tmp_path.as_posix()}/gateway.db",
            "policies_path": policies_path,
            "connectors_dir": CONFIG / "connectors",
            # Меньше 3 с задержки мока в тестах таймаута; запас — для занятой машины.
            "connector_timeout_seconds": 2.5,
            # Очистки тесты запускают сами, с фиксированными часами.
            "background_jobs": False,
            "demo_mode": True,
            **changes,
        }
    )
    env = {
        "BANK_BASE_URL": bank.base_url,
        "BANK_API_KEY": bank.api_key,
        "CRM_BASE_URL": crm.base_url,
        "CRM_API_KEY": crm.api_key,
        **extra_env,
    }
    notifier = FakeNotifier()
    plugs = {"bank": Plug(bank.transport()), "crm": Plug(crm.transport())}
    # С telegram_session работают настоящие notifier и бот.
    overrides = Overrides(
        clock=clock,
        ids=ids,
        notifier=None if telegram_session else notifier,
        transports={**plugs, **extra_transports},
        telegram_session=telegram_session,
    )
    app = create_app(settings, env=env, overrides=overrides)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://gateway",
            headers={"X-Agent-Key": AGENT_KEY},
        ) as client,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://gateway",
            headers={"X-Admin-Key": ADMIN_KEY},
        ) as operator,
    ):
        gateway = Gateway(app, client, bank, crm, clock, notifier, plugs, operator, policies_path)
        gateway.startup_seq = max((r.seq for r in await gateway.journal()), default=0)
        yield gateway
