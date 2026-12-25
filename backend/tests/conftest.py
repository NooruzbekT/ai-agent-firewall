from __future__ import annotations

import pytest

from aff.agent.bootstrap.settings import AgentSettings
from aff.gateway.bootstrap.settings import GatewaySettings
from tests.fakes.system import FixedClock, SeqIdGenerator

pytest_plugins = ["tests.support.mocks"]


@pytest.fixture(autouse=True)
def _no_settings_from_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*GatewaySettings.model_fields, *AgentSettings.model_fields):
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def ids() -> SeqIdGenerator:
    return SeqIdGenerator()
