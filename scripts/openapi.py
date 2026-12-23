"""OpenAPI шлюза и агента одним JSON в stdout: `{"gateway": ..., "agent": ...}`.

Запуск (из backend/, с его venv): `python ../scripts/openapi.py`. Стенд и `.env` не нужны:
маршруты монтируются на приложения без контейнера.
"""

from __future__ import annotations

import json
import sys

from fastapi import FastAPI

from aff.agent.bootstrap import app_factory as agent
from aff.gateway.bootstrap import app_factory as gateway


def schemas() -> dict[str, object]:
    result: dict[str, object] = {}
    for name, factory in (("gateway", gateway), ("agent", agent)):
        app = FastAPI(title=factory.TITLE)
        factory.mount_routes(app)
        result[name] = app.openapi()
    return result


if __name__ == "__main__":
    sys.stdout.write(json.dumps(schemas(), ensure_ascii=False, indent=1))
