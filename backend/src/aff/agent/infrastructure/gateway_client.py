from __future__ import annotations

import copy
from urllib.parse import quote

import httpx2

from aff.agent.domain.ports import GatewayReply, GatewayUnavailableError
from aff.shared.jsontypes import JsonObject, JsonValue

MAX_RAW_BODY = 500
SESSION_HEADER = "X-Agent-Session"


class HttpGatewayClient:
    def __init__(
        self,
        base_url: str,
        agent_key: str,
        *,
        timeout: float = 30.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx2.AsyncClient(
            base_url=base_url,
            headers={"X-Agent-Key": agent_key},
            timeout=timeout,
            transport=transport,
        )
        self._headers: dict[str, str] = {}

    def for_session(self, session: str) -> HttpGatewayClient:
        """Тот же HTTP-клиент; по сеансу шлюз ведёт метку taint."""
        clone = copy.copy(self)
        clone._headers = {SESSION_HEADER: session}
        return clone

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_actions(self) -> GatewayReply:
        return await self._send("GET", "/v1/actions")

    async def read(self, connector: str, resource: str) -> GatewayReply:
        return await self._send("GET", f"/v1/read/{_seg(connector)}/{_seg(resource)}")

    async def preview(self, action: str, params: JsonObject, reason: str | None) -> GatewayReply:
        body: dict[str, JsonValue] = {"action": action, "params": params}
        if reason:
            body["reason"] = reason
        return await self._send("POST", "/v1/intents/preview", body)

    async def get_intent(self, intent_id: str) -> GatewayReply:
        return await self._send("GET", f"/v1/intents/{_seg(intent_id)}")

    async def cancel(self, intent_id: str, reason: str | None = None) -> GatewayReply:
        body: JsonObject | None = {"reason": reason} if reason else None
        return await self._send("POST", f"/v1/intents/{_seg(intent_id)}/cancel", body)

    async def execute(
        self, intent_id: str, token: str | None, action: str, params: JsonObject
    ) -> GatewayReply:
        body: JsonObject = {"token": token, "action": action, "params": params}
        return await self._send("POST", f"/v1/intents/{_seg(intent_id)}/execute", body)

    async def rollback(self, operation_id: str) -> GatewayReply:
        return await self._send("POST", f"/v1/operations/{_seg(operation_id)}/rollback")

    async def _send(self, method: str, path: str, body: JsonObject | None = None) -> GatewayReply:
        try:
            response = await self._client.request(method, path, json=body, headers=self._headers)
        except httpx2.HTTPError as exc:
            raise GatewayUnavailableError(type(exc).__name__) from exc
        retry_after = response.headers.get("Retry-After", "")
        return GatewayReply(
            response.status_code,
            _json(response),
            int(retry_after) if retry_after.isdecimal() else None,
        )


def _seg(value: str) -> str:
    """Значение от LLM не должно менять маршрут: `/`, `?` и точки (`..`) кодируются."""
    return quote(value, safe="").replace(".", "%2E")


def _json(response: httpx2.Response) -> JsonValue:
    try:
        value: JsonValue = response.json()
    except ValueError:
        return {"raw": response.text[:MAX_RAW_BODY]}
    return value
