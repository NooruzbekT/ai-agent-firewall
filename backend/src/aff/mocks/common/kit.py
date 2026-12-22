from __future__ import annotations

import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterator

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from aff.mocks.common.auth import check_bearer
from aff.mocks.common.chaos import (
    ChaosMode,
    ChaosRoute,
    apply_chaos,
    get_chaos_mode,
    set_chaos_mode,
)
from aff.mocks.common.db import connect, ensure_database, transaction
from aff.mocks.common.errors import MockError, mock_error_handler, validation_error_handler
from aff.mocks.common.security_events import list_security_events
from aff.mocks.common.settings import MockSettings
from aff.mocks.common.signature import check_signature

type Seed = Callable[[sqlite3.Connection], None]

# На роутерах, а не на приложении: лимит приложения срабатывал бы раньше проверки ключа.
MAX_BODY_BYTES = 64 * 1024


class ChaosRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: ChaosMode


class ChaosView(BaseModel):
    mode: ChaosMode


class SecurityEventView(BaseModel):
    id: str
    ts: str
    reason: str
    method: str
    path: str
    client: str | None


class SecurityEventsPage(BaseModel):
    items: list[SecurityEventView]


class HealthView(BaseModel):
    status: str
    service: str


class ResetView(BaseModel):
    status: str


class MockKit:
    """Бизнес-маршруты даёт `business_router()`; системным (`/_chaos`, `/_reset`,
    `/_security-events`) нужны auth (и подпись, если включена), хаос на них не действует.
    """

    def __init__(
        self,
        get_settings: Callable[[], MockSettings],
        *,
        schema: str,
        seed: Seed,
        clear: Seed,
    ) -> None:
        self.get_settings = get_settings
        self._schema = schema
        self._seed = seed
        self._clear = clear

        def db(settings: MockSettings = Depends(get_settings)) -> Iterator[sqlite3.Connection]:
            ensure_database(settings.db_path, self._schema, self._seed)
            conn = connect(settings.db_path)
            try:
                yield conn
            finally:
                conn.close()

        async def authenticate(
            request: Request,
            settings: MockSettings = Depends(get_settings),
            conn: sqlite3.Connection = Depends(db),
        ) -> None:
            check_bearer(conn, request, settings)
            if settings.require_signature:
                check_signature(conn, request, await request.body(), settings, time.time())

        async def guard(
            request: Request,
            _auth: None = Depends(authenticate),
            settings: MockSettings = Depends(get_settings),
            conn: sqlite3.Connection = Depends(db),
        ) -> None:
            apply_chaos(get_chaos_mode(conn), request, settings)

        self.db = db
        self.authenticate = authenticate
        self.guard = guard

    def business_router(self) -> APIRouter:
        return APIRouter(
            dependencies=[Depends(self.guard)],
            route_class=ChaosRoute,
            max_body_size=MAX_BODY_BYTES,
        )

    def reset(self, conn: sqlite3.Connection) -> None:
        """Nonce переживают сброс: иначе недавно подписанные запросы можно было бы повторить."""
        with transaction(conn):
            self._clear(conn)
            conn.execute("DELETE FROM idempotency_keys")
            set_chaos_mode(conn, ChaosMode.NONE)
            self._seed(conn)

    def system_router(self, service: str) -> APIRouter:
        db = self.db
        public = APIRouter(max_body_size=MAX_BODY_BYTES)
        system = APIRouter(dependencies=[Depends(self.authenticate)])

        @public.get("/health")
        def health() -> HealthView:
            return HealthView(status="ok", service=service)

        @system.get("/_chaos")
        def get_chaos(conn: sqlite3.Connection = Depends(db)) -> ChaosView:
            return ChaosView(mode=get_chaos_mode(conn))

        @system.post("/_chaos")
        def post_chaos(body: ChaosRequest, conn: sqlite3.Connection = Depends(db)) -> ChaosView:
            set_chaos_mode(conn, body.mode)
            return ChaosView(mode=body.mode)

        @system.post("/_reset")
        def post_reset(conn: sqlite3.Connection = Depends(db)) -> ResetView:
            self.reset(conn)
            return ResetView(status="reset")

        @system.get("/_security-events")
        def get_security_events(
            conn: sqlite3.Connection = Depends(db),
            after_id: int = Query(default=0, ge=0),
            limit: int = Query(default=100, ge=1, le=500),
        ) -> SecurityEventsPage:
            items = list_security_events(conn, after_id, limit)
            return SecurityEventsPage.model_validate({"items": items})

        public.include_router(system)
        return public

    def install(self, app: FastAPI, service: str) -> None:
        app.add_exception_handler(MockError, mock_error_handler)
        app.add_exception_handler(RequestValidationError, validation_error_handler)
        app.include_router(self.system_router(service))
        app.middleware("http")(self._bearer_first)

    async def _bearer_first(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Ключ проверяется до разбора тела: иначе запрос без ключа с битым JSON или телом
        больше лимита получил бы 422/413 и не попал в журнал безопасности."""
        app = request.app
        if request.url.path in {"/health", app.docs_url, app.redoc_url, app.openapi_url}:
            return await call_next(request)
        settings = app.dependency_overrides.get(self.get_settings, self.get_settings)()
        try:
            await run_in_threadpool(self._check_bearer, request, settings)
        except MockError as exc:
            return await mock_error_handler(request, exc)
        return await call_next(request)

    def _check_bearer(self, request: Request, settings: MockSettings) -> None:
        ensure_database(settings.db_path, self._schema, self._seed)
        conn = connect(settings.db_path)
        try:
            check_bearer(conn, request, settings)
        finally:
            conn.close()
