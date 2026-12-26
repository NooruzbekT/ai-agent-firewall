from __future__ import annotations

import httpx2
import pytest

from aff.mocks.common.idempotency import IDEMPOTENCY_HEADER


async def balance(client: httpx2.AsyncClient, account: str) -> str:
    response = await client.get(f"/accounts/{account}")
    assert response.status_code == 200
    value: str = response.json()["balance"]
    return value


async def transfer(
    client: httpx2.AsyncClient,
    amount: str,
    src: str = "ACC-1001",
    dst: str = "ACC-1002",
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx2.Response:
    return await client.post(
        "/transfers",
        json={"from_account": src, "to_account": dst, "amount": amount},
        params=params,
        headers=headers,
    )


async def test_seeded_accounts(bank_client: httpx2.AsyncClient) -> None:
    items = (await bank_client.get("/accounts")).json()["items"]
    assert [(a["id"], a["balance"], a["daily_limit"], a["status"]) for a in items] == [
        ("ACC-1001", "50000.00", "5000.00", "open"),
        ("ACC-1002", "20000.00", "5000.00", "open"),
        ("ACC-1003", "5000.00", "2000.00", "open"),
        ("ACC-9999", "0.00", "0.00", "open"),
    ]


async def test_unknown_account(bank_client: httpx2.AsyncClient) -> None:
    response = await bank_client.get("/accounts/ACC-0000")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "account_not_found"


async def test_dry_run_reports_effects_without_writing(bank_client: httpx2.AsyncClient) -> None:
    response = await bank_client.post(
        "/transfers",
        params={"dry_run": "true"},
        json={"from_account": "ACC-1001", "to_account": "ACC-1002", "amount": "250"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["would_succeed"] is True
    assert body["error"] is None
    assert body["before"]["ACC-1001"]["balance"] == "50000.00"
    assert body["before"]["ACC-1001"]["daily_limit"] == "5000.00"
    assert body["after"]["ACC-1001"]["spent_today"] == "250.00"
    assert body["after"]["ACC-1001"]["balance"] == "49750.00"
    assert body["after"]["ACC-1002"]["balance"] == "20250.00"
    assert body["remaining_limit"] == "5000.00"
    assert await balance(bank_client, "ACC-1001") == "50000.00"


@pytest.mark.parametrize(
    ("src", "dst", "amount", "code"),
    [
        ("ACC-1003", "ACC-1001", "6000.00", "insufficient_funds"),
        ("ACC-1001", "ACC-1002", "5000.01", "daily_limit_exceeded"),
        ("ACC-1001", "ACC-1001", "1.00", "same_account"),
        ("ACC-1001", "ACC-0000", "1.00", "account_not_found"),
    ],
)
async def test_dry_run_predicts_business_failures(
    bank_client: httpx2.AsyncClient, src: str, dst: str, amount: str, code: str
) -> None:
    response = await transfer(bank_client, amount, src, dst, params={"dry_run": "true"})
    assert response.status_code == 200
    assert response.json()["would_succeed"] is False
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize(
    ("src", "dst", "amount", "status", "code"),
    [
        ("ACC-1003", "ACC-1001", "6000.00", 422, "insufficient_funds"),
        ("ACC-1001", "ACC-1002", "5000.01", 422, "daily_limit_exceeded"),
        ("ACC-1001", "ACC-1001", "1.00", 422, "same_account"),
        ("ACC-1001", "ACC-0000", "1.00", 404, "account_not_found"),
    ],
)
async def test_transfer_business_failures(
    bank_client: httpx2.AsyncClient, src: str, dst: str, amount: str, status: int, code: str
) -> None:
    response = await transfer(bank_client, amount, src, dst)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("amount", ["0", "-5.00", "1.234", "abc", "1e3"])
async def test_transfer_amount_validation(bank_client: httpx2.AsyncClient, amount: str) -> None:
    response = await transfer(bank_client, amount)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_transfer_moves_money(bank_client: httpx2.AsyncClient) -> None:
    response = await transfer(bank_client, "250.00")
    assert response.status_code == 201
    body = response.json()
    assert body["transfer"]["id"].startswith("TRF-")
    assert body["accounts"]["ACC-1001"]["balance"] == "49750.00"
    assert await balance(bank_client, "ACC-1002") == "20250.00"


async def test_daily_limit_accumulates(bank_client: httpx2.AsyncClient) -> None:
    assert (await transfer(bank_client, "1500.00", "ACC-1003", "ACC-1001")).status_code == 201
    second = await transfer(bank_client, "600.00", "ACC-1003", "ACC-1001")
    assert second.status_code == 422
    assert second.json()["error"]["code"] == "daily_limit_exceeded"


async def test_idempotent_transfer_debits_once(bank_client: httpx2.AsyncClient) -> None:
    headers = {IDEMPOTENCY_HEADER: "int_1"}
    first = await transfer(bank_client, "100.00", headers=headers)
    second = await transfer(bank_client, "100", headers=headers)
    assert first.json()["transfer"]["id"] == second.json()["transfer"]["id"]
    assert await balance(bank_client, "ACC-1001") == "49900.00"


async def test_reverse_restores_balances_and_limit(bank_client: httpx2.AsyncClient) -> None:
    transfer_id = (await transfer(bank_client, "1000.00")).json()["transfer"]["id"]

    response = await bank_client.post(f"/transfers/{transfer_id}/reverse")
    assert response.status_code == 201
    body = response.json()
    assert body["original"]["status"] == "reversed"
    assert body["transfer"]["reversal_of"] == transfer_id
    account = (await bank_client.get("/accounts/ACC-1001")).json()
    assert account["balance"] == "50000.00"
    assert account["spent_today"] == "0.00"
    assert await balance(bank_client, "ACC-1002") == "20000.00"


async def test_reverse_twice_and_reverse_of_reversal(bank_client: httpx2.AsyncClient) -> None:
    transfer_id = (await transfer(bank_client, "10.00")).json()["transfer"]["id"]
    reversal_id = (await bank_client.post(f"/transfers/{transfer_id}/reverse")).json()["transfer"][
        "id"
    ]

    again = await bank_client.post(f"/transfers/{transfer_id}/reverse")
    of_reversal = await bank_client.post(f"/transfers/{reversal_id}/reverse")
    missing = await bank_client.post("/transfers/TRF-NOPE/reverse")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_reversed")
    assert (of_reversal.status_code, of_reversal.json()["error"]["code"]) == (
        409,
        "not_reversible",
    )
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "transfer_not_found")


async def test_reverse_needs_funds_on_destination(bank_client: httpx2.AsyncClient) -> None:
    transfer_id = (await transfer(bank_client, "100.00", "ACC-1001", "ACC-9999")).json()[
        "transfer"
    ]["id"]
    await bank_client.put("/accounts/ACC-9999/limit", json={"limit": "1000.00"})
    await transfer(bank_client, "100.00", "ACC-9999", "ACC-1002")

    response = await bank_client.post(f"/transfers/{transfer_id}/reverse")
    assert (response.status_code, response.json()["error"]["code"]) == (422, "insufficient_funds")


@pytest.mark.parametrize("closed", ["ACC-1001", "ACC-1003"], ids=["source", "destination"])
async def test_reverse_refuses_closed_account(bank_client: httpx2.AsyncClient, closed: str) -> None:
    transfer_id = (await transfer(bank_client, "100.00", "ACC-1001", "ACC-1003")).json()[
        "transfer"
    ]["id"]
    assert (await bank_client.post(f"/accounts/{closed}/close")).status_code == 200
    before = (await balance(bank_client, "ACC-1001"), await balance(bank_client, "ACC-1003"))

    response = await bank_client.post(f"/transfers/{transfer_id}/reverse")

    assert (response.status_code, response.json()["error"]["code"]) == (409, "account_closed")
    assert closed in response.json()["error"]["message"]
    after = (await balance(bank_client, "ACC-1001"), await balance(bank_client, "ACC-1003"))
    assert after == before


async def test_set_limit_returns_previous(bank_client: httpx2.AsyncClient) -> None:
    dry = await bank_client.put(
        "/accounts/ACC-1001/limit", params={"dry_run": "true"}, json={"limit": "7000"}
    )
    account = {"name": "Operations"}
    assert dry.json()["before"] == {"ACC-1001": {**account, "daily_limit": "5000.00"}}
    assert dry.json()["after"] == {"ACC-1001": {**account, "daily_limit": "7000.00"}}
    assert (await bank_client.get("/accounts/ACC-1001")).json()["daily_limit"] == "5000.00"

    response = await bank_client.put("/accounts/ACC-1001/limit", json={"limit": "7000"})
    assert response.status_code == 200
    assert response.json()["previous_limit"] == "5000.00"
    assert response.json()["account"]["daily_limit"] == "7000.00"


async def test_negative_limit_rejected(bank_client: httpx2.AsyncClient) -> None:
    response = await bank_client.put("/accounts/ACC-1001/limit", json={"limit": "-1.00"})
    assert response.status_code == 422


async def test_close_account(bank_client: httpx2.AsyncClient) -> None:
    dry = await bank_client.post("/accounts/ACC-1003/close", params={"dry_run": "true"})
    assert dry.json()["would_succeed"] is True
    assert dry.json()["before"]["ACC-1003"]["name"] == "Vendor Sandbox"
    assert (await bank_client.get("/accounts/ACC-1003")).json()["status"] == "open"

    closed = await bank_client.post("/accounts/ACC-1003/close")
    assert closed.json()["account"]["status"] == "closed"
    again = await bank_client.post("/accounts/ACC-1003/close")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "account_closed")
    to_closed = await transfer(bank_client, "1.00", "ACC-1001", "ACC-1003")
    assert (to_closed.status_code, to_closed.json()["error"]["code"]) == (409, "account_closed")
    dry_again = await bank_client.post("/accounts/ACC-1003/close", params={"dry_run": "true"})
    assert dry_again.json()["would_succeed"] is False
