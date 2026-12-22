from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import httpx2
from fastapi import FastAPI

from aff.gateway.infrastructure.connectors.factory import CODE_CONNECTORS
from tests.integration.conftest import CONFIG, GatewayFactory
from tests.support.inventory_mock import INITIAL, INVENTORY_KEY, ITEM, create_inventory

ACTION = "inventory.update_item"
PARAMS: dict[str, Any] = {"item_id": ITEM, "qty": 25}
MANIFEST = """\
connector: inventory
base_url_env: INVENTORY_BASE_URL
auth: {type: bearer, secret_env: INVENTORY_API_KEY}
actions:
  update_item:
    description: Изменение остатка и места хранения
    schema:
      item_id: str
      qty: int>=0?
      location: str?
    simulation: snapshot
    reversibility: compensatable
    agent_fields: [id, qty, location]
    http:
      request: {method: PATCH, path: "/items/{item_id}", body: [qty, location]}
      snapshot: {path: "/items/{item_id}", key: item_id}
      after: {merge: [qty, location]}
      compensation:
        method: PATCH
        path: "/items/{item_id}"
        body_from: response.previous
"""
RULE = "  - {id: inventory-allow, action: inventory.update_item, effect: allow}\n"


def connectors_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "connectors"
    folder.mkdir()
    for name in ("bank.yaml", "crm.yaml"):
        shutil.copyfile(CONFIG / "connectors" / name, folder / name)
    (folder / "inventory.yaml").write_text(MANIFEST, encoding="utf-8")
    return folder


async def item(inventory: FastAPI) -> dict[str, Any]:
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=inventory),
        base_url="http://inventory-mock",
        headers={"Authorization": f"Bearer {INVENTORY_KEY}"},
    ) as client:
        response = await client.get(f"/items/{ITEM}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_new_connector_without_core_changes(
    make_gateway: GatewayFactory, tmp_path: Path
) -> None:
    """Манифест, правило политики и переменные окружения; в src/ ни строки."""
    assert "inventory" not in CODE_CONNECTORS
    inventory = create_inventory()
    gateway = await make_gateway(
        connectors_dir=connectors_dir(tmp_path),
        extra_env={
            "INVENTORY_BASE_URL": "http://inventory-mock",
            "INVENTORY_API_KEY": INVENTORY_KEY,
        },
        extra_transports={"inventory": httpx2.ASGITransport(app=inventory)},
    )

    actions = (await gateway.client.get("/v1/actions")).json()["items"]
    update = next(a for a in actions if a["name"] == ACTION)
    assert update["reversibility"] == "compensatable"
    tools = (await gateway.client.get("/v1/tools")).json()["tools"]
    assert "inventory__update_item" in {t["function"]["name"] for t in tools}

    # Без правила новое действие закрыто политикой по умолчанию.
    denied = (await gateway.preview(ACTION, PARAMS)).json()["intent"]
    assert denied["status"] == "denied"
    with gateway.policies_path.open("a", encoding="utf-8") as policies:
        policies.write(RULE)
    assert (await gateway.operator.post("/admin/policies/reload")).status_code == 200

    preview = (await gateway.preview(ACTION, PARAMS)).json()
    intent = preview["intent"]
    assert intent["status"] == "approved", preview
    assert [(d["path"], d["before"], d["after"]) for d in intent["preview"]["effects"]["diff"]] == [
        (f"{ITEM}.qty", 40, 25)
    ]
    assert await item(inventory) == INITIAL

    executed = await gateway.execute(intent["id"], preview["token"], ACTION, PARAMS)
    assert executed.status_code == 200, executed.text
    operation = executed.json()["operation"]
    assert operation["status"] == "executed"
    assert (await item(inventory))["qty"] == 25

    rolled_back = await gateway.client.post(f"/v1/operations/{operation['id']}/rollback")
    assert rolled_back.status_code == 200, rolled_back.text
    assert rolled_back.json()["operation"]["status"] == "rolled_back"
    assert await item(inventory) == INITIAL

    assert await gateway.events(intent["id"]) == [
        "agent_request",
        "policy_evaluated",
        "shadow_executed",
        "token_issued",
        "agent_request",
        "operation_started",
        "operation_executed",
        "agent_request",
        "rollback_requested",
        "rollback_completed",
    ]
