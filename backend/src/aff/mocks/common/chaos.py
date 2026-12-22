from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Coroutine
from enum import StrEnum
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

from aff.mocks.common.db import get_state, set_state
from aff.mocks.common.errors import MockError
from aff.mocks.common.settings import MockSettings

COMPENSATION_HEADER = "X-Compensation"
_STATE_KEY = "chaos_mode"
_DELAY_ATTR = "chaos_delay"


class ChaosMode(StrEnum):
    NONE = "none"
    ERROR_500 = "error_500"
    TIMEOUT = "timeout"
    SLOW = "slow"
    FAIL_COMPENSATION = "fail_compensation"


def get_chaos_mode(conn: sqlite3.Connection) -> ChaosMode:
    return ChaosMode(get_state(conn, _STATE_KEY, ChaosMode.NONE))


def set_chaos_mode(conn: sqlite3.Connection, mode: ChaosMode) -> None:
    set_state(conn, _STATE_KEY, mode)


def is_compensation(request: Request) -> bool:
    return request.headers.get(COMPENSATION_HEADER, "").strip().lower() == "true"


def apply_chaos(mode: ChaosMode, request: Request, settings: MockSettings) -> None:
    """Сбои прерывают запрос до обработчика; задержки отдаёт `ChaosRoute` после него.

    Поэтому `timeout` всё равно обрабатывает запрос, даже если клиент перестал ждать, как
    реальный перегруженный API, в том числе под in-process ASGI-транспортом, где дедлайн
    клиента отменяет само приложение.
    """
    if mode is ChaosMode.ERROR_500:
        raise MockError(500, "chaos_error", "Injected failure")
    if mode is ChaosMode.FAIL_COMPENSATION and is_compensation(request):
        raise MockError(500, "chaos_error", "Injected compensation failure")
    delay = 0.0
    if mode is ChaosMode.TIMEOUT:
        delay = settings.timeout_delay_seconds
    elif mode is ChaosMode.SLOW:
        delay = settings.slow_delay_seconds
    setattr(request.state, _DELAY_ATTR, delay)


class ChaosRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def delayed(request: Request) -> Response:
            response = await handler(request)
            delay = getattr(request.state, _DELAY_ATTR, 0.0)
            if delay:
                await asyncio.sleep(delay)
            return response

        return delayed
