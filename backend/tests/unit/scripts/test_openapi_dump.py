from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from aff.agent.bootstrap.app_factory import TITLE as AGENT_TITLE
from aff.gateway.bootstrap.app_factory import TITLE as GATEWAY_TITLE

SCRIPT = Path(__file__).parents[4] / "scripts" / "openapi.py"


def test_dump_has_both_services_without_settings() -> None:
    spec = importlib.util.spec_from_file_location("openapi_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    schemas = json.loads(json.dumps(module.schemas()))

    assert schemas["gateway"]["info"]["title"] == GATEWAY_TITLE
    assert schemas["agent"]["info"]["title"] == AGENT_TITLE
    assert {"/v1/intents/preview", "/admin/summary", "/admin/audit"} <= set(
        schemas["gateway"]["paths"]
    )
    assert set(schemas["agent"]["paths"]) == {
        "/runs",
        "/runs/{run_id}",
        "/runs/{run_id}/cancel",
        "/scenarios",
        "/attack/bypass",
        "/health",
    }
