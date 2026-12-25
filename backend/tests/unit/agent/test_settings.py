from __future__ import annotations

import pytest

from aff.agent.bootstrap.settings import AgentSettings


def test_empty_variable_means_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in AgentSettings.model_fields:
        monkeypatch.setenv(name.upper(), "")
    monkeypatch.setenv("AGENT_API_KEY", "agent-key")
    monkeypatch.setenv("AGENT_OPERATOR_KEY", "operator-key")

    settings = AgentSettings.model_validate({})

    for name, field in AgentSettings.model_fields.items():
        if not field.is_required():
            assert getattr(settings, name) == field.default
