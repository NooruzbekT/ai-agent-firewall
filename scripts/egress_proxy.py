"""Выход агента к LLM в Compose: обратный прокси на один метод одного API.

Адрес, ключ и модель LLM задаёт только этот процесс, от агента берутся текст сообщений и схемы
функций: чужой код в агенте не выйдет ни на другой адрес, ни к тому же провайдеру со своим ключом.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx2
import uvicorn
from fastapi import FastAPI, Request, Response

from aff.agent.bootstrap.settings import AgentSettings

PORT = 3128
MAX_BODY_BYTES = 4 * 1024 * 1024
CONNECT_TIMEOUT_SECONDS = 10.0
# Первым срабатывает таймаут агента: его он не повторяет, а 504 от прокси повторил бы.
TIMEOUT_MARGIN_SECONDS = 5.0
PASSED_HEADERS = ("content-type", "retry-after")
TOOL_FIELDS = ("tools", "tool_choice")
MESSAGE_FIELDS = ("role", "content", "name", "tool_calls", "tool_call_id")

log = logging.getLogger("egress")


def _default(name: str) -> str:
    return str(AgentSettings.model_fields[name].default)


@dataclass(frozen=True, slots=True)
class Upstream:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    timeout: float

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Upstream:
        url = env.get("LLM_BASE_URL", "").strip() or _default("llm_base_url")
        try:
            parts = urlsplit(url)
            valid = parts.scheme == "https" and parts.hostname and parts.port != 0
            httpx2.URL(url)
        except (ValueError, httpx2.InvalidURL):
            valid = False
        if not valid:
            raise ValueError("LLM_BASE_URL must be an https URL")
        api_key = env.get("LLM_API_KEY", "").strip()
        if not (api_key.isascii() and api_key.isprintable()):
            raise ValueError("LLM_API_KEY must contain only ASCII characters")
        raw_timeout = env.get("LLM_TIMEOUT_SECONDS", "").strip() or _default("llm_timeout_seconds")
        try:
            timeout = float(raw_timeout)
        except ValueError:
            raise ValueError("LLM_TIMEOUT_SECONDS must be a number") from None
        model = env.get("LLM_MODEL", "").strip() or _default("llm_model")
        return cls(url.rstrip("/"), api_key, model, timeout + TIMEOUT_MARGIN_SECONDS)


def llm_request(raw: bytes, model: str) -> bytes:
    """Запрос агента без того, с чем провайдер сам пошёл бы в сеть: ссылок на картинки и файлы в
    `content`, серверных инструментов (`type` не `function`), прочих полей запроса и сообщений."""
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("body must be an object")
    messages = []
    for message in body.get("messages") or ():
        if not isinstance(message.get("content"), str | None):
            raise ValueError("message content must be text")
        messages.append({name: message[name] for name in MESSAGE_FIELDS if name in message})
    for tool in body.get("tools") or ():
        if tool["type"] != "function":
            raise ValueError("only function tools are allowed")
    passed = {"model": model, "messages": messages}
    passed |= {name: body[name] for name in TOOL_FIELDS if name in body}
    return json.dumps(passed, ensure_ascii=False, allow_nan=False).encode()


def create_app(upstream: Upstream, transport: httpx2.AsyncBaseTransport | None = None) -> FastAPI:
    client = httpx2.AsyncClient(
        base_url=upstream.base_url + "/",
        headers={"Authorization": f"Bearer {upstream.api_key}"},
        timeout=httpx2.Timeout(upstream.timeout, connect=CONNECT_TIMEOUT_SECONDS),
        follow_redirects=False,
        transport=transport,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with client:
            yield

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        max_body_size=MAX_BODY_BYTES,
    )

    @app.post("/chat/completions")
    async def complete(request: Request) -> Response:
        try:
            content = llm_request(await request.body(), upstream.model)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            log.warning("request rejected: %s", type(exc).__name__)
            return Response(status_code=400)
        try:
            answer = await client.post(
                "chat/completions", content=content, headers={"Content-Type": "application/json"}
            )
        except httpx2.TimeoutException:
            return Response(status_code=504)
        except httpx2.HTTPError as exc:
            log.warning("LLM unreachable: %s", type(exc).__name__)
            return Response(status_code=502)
        headers = {name: answer.headers[name] for name in PASSED_HEADERS if name in answer.headers}
        return Response(answer.content, answer.status_code, headers)

    return app


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        upstream = Upstream.from_env(os.environ)
    except ValueError as exc:
        print(f"egress: {exc}", file=sys.stderr)
        return 1
    log.info("passes POST /chat/completions to %s", upstream.base_url)
    uvicorn.run(
        create_app(upstream),
        host="0.0.0.0",  # noqa: S104 — слушает внутри контейнера
        port=PORT,
        proxy_headers=False,
        server_header=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
