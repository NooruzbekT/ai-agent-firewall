from __future__ import annotations

from aff.gateway.bootstrap.app_factory import create_app
from aff.gateway.bootstrap.settings import GatewaySettings
from aff.shared.logging import configure_logging

settings = GatewaySettings()  # type: ignore[call-arg]
configure_logging(settings.log_level)
app = create_app(settings)
