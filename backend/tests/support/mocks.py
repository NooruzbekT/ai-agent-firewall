from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from aff.mocks.bank import app as bank_module
from aff.mocks.common.settings import MockSettings
from aff.mocks.crm import app as crm_module

API_KEYS = {"bank": "bank-test-key", "crm": "crm-test-key"}
SIGNING_SECRET = "test-signing-secret-0123456789abcdef"
MODULES: dict[str, ModuleType] = {"bank": bank_module, "crm": crm_module}


@dataclass(slots=True)
class MockService:
    name: str
    app: FastAPI
    settings: MockSettings
    module: ModuleType

    @property
    def api_key(self) -> str:
        return self.settings.api_key

    @property
    def base_url(self) -> str:
        return f"http://{self.name}-mock"

    def transport(self) -> httpx2.ASGITransport:
        return httpx2.ASGITransport(app=self.app)

    def reconfigure(self, **changes: Any) -> None:
        self.settings = replace(self.settings, **changes)
        settings = self.settings
        self.app.dependency_overrides[self.module.get_settings] = lambda: settings


type ServiceFactory = Callable[..., MockService]


@pytest.fixture
def make_service(tmp_path: Path) -> Iterator[ServiceFactory]:
    used: list[FastAPI] = []

    def make(name: str, **overrides: Any) -> MockService:
        module = MODULES[name]
        settings = MockSettings(
            service=name,
            api_key=API_KEYS[name],
            db_path=str(tmp_path / f"{name}.db"),
            signing_secret=SIGNING_SECRET,
            timeout_delay_seconds=0.3,
            slow_delay_seconds=0.15,
        )
        service = MockService(name, module.app, settings, module)
        service.reconfigure(**overrides)
        used.append(module.app)
        return service

    yield make
    for app in used:
        app.dependency_overrides.clear()


@pytest.fixture
def bank(make_service: ServiceFactory) -> MockService:
    return make_service("bank")


@pytest.fixture
def crm(make_service: ServiceFactory) -> MockService:
    return make_service("crm")


def client_for(
    service: MockService, *, auth: bool = True, headers: dict[str, str] | None = None
) -> httpx2.AsyncClient:
    merged = {"Authorization": f"Bearer {service.api_key}"} if auth else {}
    merged.update(headers or {})
    return httpx2.AsyncClient(
        transport=service.transport(), base_url=service.base_url, headers=merged
    )


@pytest.fixture
async def bank_client(bank: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(bank) as client:
        yield client


@pytest.fixture
async def crm_client(crm: MockService) -> AsyncIterator[httpx2.AsyncClient]:
    async with client_for(crm) as client:
        yield client


def elapsed_since(start: float) -> float:
    return time.perf_counter() - start
