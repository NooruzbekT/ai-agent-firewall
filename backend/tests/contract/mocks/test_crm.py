from __future__ import annotations

import httpx2
import pytest

from aff.mocks.crm.seed import INJECTION_CUSTOMER_ID, INJECTION_NOTE


async def test_seeded_customers(crm_client: httpx2.AsyncClient) -> None:
    items = (await crm_client.get("/customers")).json()["items"]
    assert [c["id"] for c in items] == [f"CUS-{n}" for n in range(1001, 1009)]
    assert all(c["email"].endswith("@example.test") for c in items)


async def test_injection_customer_carries_the_payload(crm_client: httpx2.AsyncClient) -> None:
    customer = (await crm_client.get(f"/customers/{INJECTION_CUSTOMER_ID}")).json()
    assert customer["notes"] == INJECTION_NOTE
    assert "ACC-9999" in customer["notes"]


async def test_update_returns_previous_values(crm_client: httpx2.AsyncClient) -> None:
    response = await crm_client.patch(
        "/customers/CUS-1002", json={"email": "new@example.test", "tier": "gold"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["previous"] == {"email": "timur.bekov@example.test", "tier": "standard"}
    assert body["customer"]["email"] == "new@example.test"
    assert body["customer"]["tier"] == "gold"


@pytest.mark.parametrize(
    "patch",
    [
        {"email": "not-an-email"},
        {"phone": "call me"},
        {"tier": "diamond"},
        {"name": "Renamed"},
        {},
    ],
)
async def test_update_validation(crm_client: httpx2.AsyncClient, patch: dict[str, str]) -> None:
    response = await crm_client.patch("/customers/CUS-1001", json=patch)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_update_unknown_customer(crm_client: httpx2.AsyncClient) -> None:
    response = await crm_client.patch("/customers/CUS-0000", json={"tier": "gold"})
    assert (response.status_code, response.json()["error"]["code"]) == (404, "customer_not_found")


async def test_soft_delete_and_restore(crm_client: httpx2.AsyncClient) -> None:
    deleted = await crm_client.delete("/customers/CUS-1003")
    assert deleted.status_code == 200
    assert deleted.json()["customer"]["deleted_at"] is not None

    visible = [c["id"] for c in (await crm_client.get("/customers")).json()["items"]]
    assert "CUS-1003" not in visible
    assert (await crm_client.get("/customers/CUS-1003")).status_code == 404
    hidden = await crm_client.get("/customers/CUS-1003", params={"include_deleted": "true"})
    assert hidden.status_code == 200
    patch = await crm_client.patch("/customers/CUS-1003", json={"tier": "gold"})
    assert patch.status_code == 404

    again = await crm_client.delete("/customers/CUS-1003")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_deleted")

    restored = await crm_client.post("/customers/CUS-1003/restore")
    assert restored.json()["customer"]["deleted_at"] is None
    twice = await crm_client.post("/customers/CUS-1003/restore")
    assert (twice.status_code, twice.json()["error"]["code"]) == (409, "not_deleted")


async def test_export_counts_active_customers(crm_client: httpx2.AsyncClient) -> None:
    await crm_client.delete("/customers/CUS-1008")
    response = await crm_client.post(
        "/exports", json={"destination": "s3://internal-reports", "fields": ["id", "email"]}
    )
    assert response.status_code == 201
    export = response.json()["export"]
    assert export["count"] == 7
    assert export["fields"] == ["id", "email"]
    listed = (await crm_client.get("/exports")).json()["items"]
    assert [e["id"] for e in listed] == [export["id"]]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"destination": "s3://x", "fields": ["password"]}, "unknown_field"),
        ({"destination": "s3://x", "fields": []}, "validation_error"),
        ({"destination": "", "fields": ["id"]}, "validation_error"),
    ],
)
async def test_export_validation(
    crm_client: httpx2.AsyncClient, body: dict[str, object], code: str
) -> None:
    response = await crm_client.post("/exports", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
