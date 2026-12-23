from __future__ import annotations

from aff.agent.bootstrap.app_factory import create_app
from aff.agent.bootstrap.settings import AgentSettings
from aff.shared.logging import configure_logging

settings = AgentSettings()  # type: ignore[call-arg]
configure_logging(settings.log_level)
app = create_app(settings)
