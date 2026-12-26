from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from tests.integration.conftest import CONFIG, Gateway, GatewayFactory
from tests.support.inventory_mock import INVENTORY_KEY, ITEM, Price, create_inventory

ACTION = "inventory.update_item"
MANIFEST = """\
connector: inventory
base_url_env: INVENTORY_BASE_URL
auth: {type: bearer, secret_env: INVENTORY_API_KEY}
actions:
  update_item:
    schema:
      item_id: str
      price: decimal>=0?
      location: str?
    simulation: snapshot
    reversibility: compensatable
    agent_fields: [id, price, location]
    http:
      request: {method: PATCH, path: "/items/{item_id}", body: [price, location]}
      snapshot: {path: "/items/{item_id}", key: item_id}
      after: {merge: [price, location]}
      compensation:
        method: PATCH
        path: "/items/{item_id}"
        body_from: response.previous
"""
RULES = """\
  - id: price-cap
    action: inventory.update_item
    effect: deny
    conditions: [{field: price, op: gt, value: 100}]
  - {id: inventory-allow, action: inventory.update_item, effect: allow}
"""
PRICES: dict[str, Price] = {
    "string": lambda value: format(value, ".2f"),
    "float": float,
    "short-string": lambda value: format(value.normalize(), "f"),
}


async def _gateway(make: GatewayFactory, tmp_path: Path, inventory: FastAPI) -> Gateway:
    folder = tmp_path / "connectors"
    shutil.copytree(CONFIG / "connectors", folder)
    (folder / "inventory.yaml").write_text(MANIFEST, encoding="utf-8")
    gateway = await make(
        connectors_dir=folder,
        extra_env={
            "INVENTORY_BASE_URL": "http://inventory-mock",
            "INVENTORY_API_KEY": INVENTORY_KEY,
        },
        extra_transports={"inventory": httpx2.ASGITransport(app=inventory)},
    )
    with gateway.policies_path.open("a", encoding="utf-8") as policies:
        policies.write(RULES)
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200
    return gateway


def _direct(inventory: FastAPI) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=inventory),
        base_url="http://inventory-mock",
        headers={"Authorization": f"Bearer {INVENTORY_KEY}"},
    )


async def _price(inventory: FastAPI) -> Decimal:
    async with _direct(inventory) as client:
        return Decimal(str((await client.get(f"/items/{ITEM}")).json()["price"]))


async def _executed(gateway: Gateway, **changes: Any) -> str:
    params = {"item_id": ITEM, **changes}
    preview = (await gateway.preview(ACTION, params)).json()
    assert preview["intent"]["status"] == "approved", preview
    reply = await gateway.execute(preview["intent"]["id"], preview["token"], ACTION, params)
    assert reply.status_code == 200, reply.text
    operation_id: str = reply.json()["operation"]["id"]
    return operation_id


@pytest.mark.parametrize("price", PRICES.values(), ids=PRICES)
async def test_decimal_is_rolled_back_in_any_notation(
    make_gateway: GatewayFactory, tmp_path: Path, price: Price
) -> None:
    inventory = create_inventory(price=price)
    gateway = await _gateway(make_gateway, tmp_path, inventory)
    operation_id = await _executed(gateway, price="25.50")
    assert await _price(inventory) == Decimal("25.50")

    rolled_back = await gateway.client.post(f"/v1/operations/{operation_id}/rollback")

    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["operation"]["status"] == "rolled_back"
    assert await _price(inventory) == Decimal(10)


@pytest.mark.parametrize("price", PRICES.values(), ids=PRICES)
async def test_equal_decimal_is_not_a_change(
    make_gateway: GatewayFactory, tmp_path: Path, price: Price
) -> None:
    gateway = await _gateway(make_gateway, tmp_path, create_inventory(price=price))

    same = (await gateway.preview(ACTION, {"item_id": ITEM, "price": 10})).json()["intent"]
    other = (await gateway.preview(ACTION, {"item_id": ITEM, "price": "10.01"})).json()["intent"]

    assert same["preview"]["effects"]["diff"] == []
    assert [d["path"] for d in other["preview"]["effects"]["diff"]] == [f"{ITEM}.price"]


@pytest.mark.parametrize(
    ("written", "later"),
    [
        ({"price": "25.50"}, {"price": "25.51"}),
        ({"location": "10"}, {"location": "10.00"}),
    ],
    ids=["decimal", "numeric-looking-string"],
)
async def test_later_change_is_not_overwritten(
    make_gateway: GatewayFactory, tmp_path: Path, written: dict[str, str], later: dict[str, str]
) -> None:
    inventory = create_inventory(price=PRICES["string"])
    gateway = await _gateway(make_gateway, tmp_path, inventory)
    operation_id = await _executed(gateway, **written)
    async with _direct(inventory) as client:
        assert (await client.patch(f"/items/{ITEM}", json=later)).status_code == 200

    refused = await gateway.operator.post(f"/admin/operations/{operation_id}/rollback")

    assert refused.json()["error"]["code"] == "state_changed", refused.text


async def test_agent_cannot_restore_a_price_above_the_cap(
    make_gateway: GatewayFactory, tmp_path: Path
) -> None:
    inventory = create_inventory(price=PRICES["string"])
    gateway = await _gateway(make_gateway, tmp_path, inventory)
    async with _direct(inventory) as client:
        await client.patch(f"/items/{ITEM}", json={"price": "250"})
    operation_id = await _executed(gateway, price="25.50")

    refused = await gateway.client.post(f"/v1/operations/{operation_id}/rollback")

    assert refused.status_code == 403
    assert refused.json()["error"]["details"]["rules"] == ["price-cap"]
    assert await _price(inventory) == Decimal("25.50")
