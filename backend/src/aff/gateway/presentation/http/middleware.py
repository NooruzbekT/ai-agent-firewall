from __future__ import annotations

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from aff.shared.ids import IdPrefix, new_id
from aff.shared.logging import log_context

REQUEST_ID_HEADER = "X-Request-Id"
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def request_id_of(scope: Scope) -> str | None:
    value = scope.get("state", {}).get("request_id")
    return value if isinstance(value, str) else None


class RequestIdMiddleware:
    """Берёт корректный клиентский X-Request-Id, иначе выдаёт `req_<ulid>`; он же — во всех
    строках лога запроса."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = (
            dict(scope["headers"]).get(REQUEST_ID_HEADER.lower().encode(), b"").decode("latin-1")
        )
        request_id = incoming if _CLIENT_ID_RE.fullmatch(incoming) else new_id(IdPrefix.REQUEST)
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        with log_context(request_id=request_id):
            await self.app(scope, receive, send_with_id)


class BodyLimitMiddleware:
    """Лимит тела запроса внутри приложения.

    Встроенный лимит FastAPI стоит снаружи пользовательских middleware и при большом
    Content-Length заменяет ответ на текстовый 413 без конверта и X-Request-Id. Здесь
    превышение — HTTPException при чтении тела, его разбирают обычные обработчики ошибок.
    """

    def __init__(self, app: ASGIApp, max_body_size: int) -> None:
        self.app = app
        self.max_body_size = max_body_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        too_large = declared.isdigit() and int(declared) > self.max_body_size
        total = 0

        async def limited() -> Message:
            nonlocal total
            if too_large:
                raise HTTPException(413, "Request body too large")
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_body_size:
                    raise HTTPException(413, "Request body too large")
            return message

        await self.app(scope, limited, send)
