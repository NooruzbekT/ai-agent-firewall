from __future__ import annotations

import sqlite3
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from aff.mocks.common.idempotency import (
    IDEMPOTENCY_HEADER,
    request_fingerprint,
    run_idempotent,
)
from aff.mocks.common.kit import MAX_BODY_BYTES, MockKit
from aff.mocks.common.security_events import request_target
from aff.mocks.common.settings import MockSettings, load_settings
from aff.mocks.crm import repository as repo
from aff.mocks.crm.seed import SCHEMA, clear, seed

SERVICE = "crm-mock"


@lru_cache
def get_settings() -> MockSettings:
    return load_settings("CRM")


kit = MockKit(get_settings, schema=SCHEMA, seed=seed, clear=clear)
DbDep = Annotated[sqlite3.Connection, Depends(kit.db)]
IdempotencyKey = Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)]
IncludeDeleted = Annotated[bool, Query()]

Email = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)]
Phone = Annotated[str, Field(pattern=r"^\+?[0-9 ()-]{5,32}$")]
Tier = Literal["standard", "gold", "platinum"]


class CustomerPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    email: Email | None = None
    phone: Phone | None = None
    tier: Tier | None = None


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    destination: Annotated[str, Field(min_length=1, max_length=256)]
    fields: Annotated[list[str], Field(min_length=1, max_length=len(repo.EXPORTABLE_FIELDS))]


router = kit.business_router()


@router.get("/customers")
def list_customers(conn: DbDep, include_deleted: IncludeDeleted = False) -> JSONResponse:
    return JSONResponse({"items": repo.list_customers(conn, include_deleted=include_deleted)})


@router.get("/customers/{customer_id}")
def get_customer(
    customer_id: str, conn: DbDep, include_deleted: IncludeDeleted = False
) -> JSONResponse:
    return JSONResponse(repo.get_customer(conn, customer_id, include_deleted=include_deleted))


@router.patch("/customers/{customer_id}")
def patch_customer(
    request: Request,
    customer_id: str,
    body: CustomerPatch,
    conn: DbDep,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    changes = body.model_dump(exclude_none=True)
    fp = request_fingerprint("PATCH", request_target(request), changes)
    return run_idempotent(
        conn, idempotency_key, fp, lambda: (200, repo.update_customer(conn, customer_id, changes))
    )


@router.delete("/customers/{customer_id}")
def delete_customer(
    request: Request, customer_id: str, conn: DbDep, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    fp = request_fingerprint("DELETE", request_target(request), None)
    return run_idempotent(
        conn, idempotency_key, fp, lambda: (200, repo.delete_customer(conn, customer_id))
    )


@router.post("/customers/{customer_id}/restore")
def restore_customer(
    request: Request, customer_id: str, conn: DbDep, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    fp = request_fingerprint("POST", request_target(request), None)
    return run_idempotent(
        conn, idempotency_key, fp, lambda: (200, repo.restore_customer(conn, customer_id))
    )


@router.post("/exports")
def create_export(
    request: Request, body: ExportRequest, conn: DbDep, idempotency_key: IdempotencyKey = None
) -> JSONResponse:
    fp = request_fingerprint("POST", request_target(request), body.model_dump(mode="json"))
    return run_idempotent(
        conn,
        idempotency_key,
        fp,
        lambda: (201, repo.create_export(conn, body.destination, body.fields)),
    )


@router.get("/exports")
def list_exports(conn: DbDep) -> JSONResponse:
    return JSONResponse({"items": repo.list_exports(conn)})


app = FastAPI(title=SERVICE, max_body_size=MAX_BODY_BYTES)
kit.install(app, SERVICE)
app.include_router(router)
