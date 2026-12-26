from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

INVENTORY_KEY = "inventory-test-key"
ITEM = "ITM-1"
INITIAL = {"id": ITEM, "name": "Болт M8", "qty": 40, "location": "A-1"}

type Price = Callable[[Decimal], object]


class ItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    qty: int | None = Field(default=None, ge=0)
    location: str | None = None
    price: Decimal | None = Field(default=None, ge=0)


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": code}}, status_code=status)


def create_inventory(api_key: str = INVENTORY_KEY, *, price: Price | None = None) -> FastAPI:
    """Склад с GET/PATCH /items/{id}, не известный ядру шлюза.

    `price` — вид, в котором цена хранится и отдаётся; без него цены у товара нет.
    """
    items: dict[str, dict[str, Any]] = {ITEM: dict(INITIAL)}
    if price is not None:
        items[ITEM]["price"] = price(Decimal("10"))
    replies: dict[str, dict[str, Any]] = {}
    app = FastAPI()

    @app.middleware("http")
    async def bearer(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        given = request.headers.get("authorization", "").encode()
        allowed = hmac.compare_digest(given, f"Bearer {api_key}".encode())
        if request.url.path != "/health" and not allowed:
            return _error(401, "unauthorized")
        return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/items/{item_id}", response_model=None)
    def get_item(item_id: str) -> dict[str, Any] | JSONResponse:
        item = items.get(item_id)
        return dict(item) if item is not None else _error(404, "item_not_found")

    @app.patch("/items/{item_id}", response_model=None)
    def patch_item(
        item_id: str,
        patch: ItemPatch,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any] | JSONResponse:
        if idempotency_key is not None and idempotency_key in replies:
            return replies[idempotency_key]
        item = items.get(item_id)
        if item is None:
            return _error(404, "item_not_found")
        changes = patch.model_dump(exclude_none=True)
        if not changes:
            return _error(422, "nothing_to_update")
        if price is not None and "price" in changes:
            changes["price"] = price(changes["price"])
        previous = {name: item[name] for name in changes}
        item.update(changes)
        reply = {"item": dict(item), "previous": previous}
        if idempotency_key is not None:
            replies[idempotency_key] = reply
        return reply

    return app
