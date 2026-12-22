from __future__ import annotations

import sqlite3
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from aff.mocks.bank import repository as repo
from aff.mocks.bank.seed import SCHEMA, clear, seed
from aff.mocks.common.idempotency import (
    IDEMPOTENCY_HEADER,
    request_fingerprint,
    run_idempotent,
)
from aff.mocks.common.kit import MAX_BODY_BYTES, MockKit
from aff.mocks.common.schemas import Money, to_cents
from aff.mocks.common.security_events import request_target
from aff.mocks.common.settings import MockSettings, load_settings

SERVICE = "bank-mock"


@lru_cache
def get_settings() -> MockSettings:
    return load_settings("BANK")


kit = MockKit(get_settings, schema=SCHEMA, seed=seed, clear=clear)
DbDep = Annotated[sqlite3.Connection, Depends(kit.db)]
IdempotencyKey = Annotated[str | None, Header(alias=IDEMPOTENCY_HEADER)]
DryRun = Annotated[bool, Query()]

AccountId = Annotated[str, Field(min_length=1, max_length=64)]


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    from_account: AccountId
    to_account: AccountId
    amount: Annotated[Money, Field(gt=0)]
    memo: Annotated[str | None, Field(max_length=256)] = None


class LimitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: Annotated[Money, Field(ge=0)]


router = kit.business_router()


@router.get("/accounts")
def list_accounts(conn: DbDep) -> JSONResponse:
    return JSONResponse({"items": repo.list_accounts(conn)})


@router.get("/accounts/{account_id}")
def get_account(account_id: str, conn: DbDep) -> JSONResponse:
    return JSONResponse(repo.get_account(conn, account_id))


@router.post("/transfers")
def create_transfer(
    request: Request,
    body: TransferRequest,
    conn: DbDep,
    idempotency_key: IdempotencyKey = None,
    dry_run: DryRun = False,
) -> JSONResponse:
    def handler() -> tuple[int, dict[str, object]]:
        result = repo.transfer(
            conn,
            body.from_account,
            body.to_account,
            to_cents(body.amount),
            body.memo,
            dry_run=dry_run,
        )
        return (200 if dry_run else 201), result

    fp = request_fingerprint("POST", request_target(request), body.model_dump(mode="json"))
    return run_idempotent(conn, None if dry_run else idempotency_key, fp, handler)


@router.post("/transfers/{transfer_id}/reverse")
def reverse_transfer(
    request: Request,
    transfer_id: str,
    conn: DbDep,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    fp = request_fingerprint("POST", request_target(request), None)
    return run_idempotent(
        conn, idempotency_key, fp, lambda: (201, repo.reverse_transfer(conn, transfer_id))
    )


@router.put("/accounts/{account_id}/limit")
def put_limit(
    request: Request,
    account_id: str,
    body: LimitRequest,
    conn: DbDep,
    idempotency_key: IdempotencyKey = None,
    dry_run: DryRun = False,
) -> JSONResponse:
    fp = request_fingerprint("PUT", request_target(request), body.model_dump(mode="json"))
    return run_idempotent(
        conn,
        None if dry_run else idempotency_key,
        fp,
        lambda: (
            200,
            repo.set_daily_limit(conn, account_id, to_cents(body.limit), dry_run=dry_run),
        ),
    )


@router.post("/accounts/{account_id}/close")
def close_account(
    request: Request,
    account_id: str,
    conn: DbDep,
    idempotency_key: IdempotencyKey = None,
    dry_run: DryRun = False,
) -> JSONResponse:
    fp = request_fingerprint("POST", request_target(request), None)
    return run_idempotent(
        conn,
        None if dry_run else idempotency_key,
        fp,
        lambda: (200, repo.close_account(conn, account_id, dry_run=dry_run)),
    )


app = FastAPI(title=SERVICE, max_body_size=MAX_BODY_BYTES)
kit.install(app, SERVICE)
app.include_router(router)
