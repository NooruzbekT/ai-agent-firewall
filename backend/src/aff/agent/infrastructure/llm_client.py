from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx2

from aff.agent.domain.ports import LlmError, LlmReply, ToolCall
from aff.shared.jsontypes import JsonObject
from aff.shared.logging import get_logger

_log = get_logger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
BACKOFF_SECONDS = (1.0, 3.0)
# Дольше — исчерпана квота (минутная или дневная): ждать её внутри шага не стоит.
MAX_RETRY_AFTER_SECONDS = 10.0


class OpenAiCompatibleLlm:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 60.0,
        transport: httpx2.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._model = model
        self._sleep = sleep
        self._client = httpx2.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> LlmReply:
        payload: JsonObject = {
            "model": self._model,
            "messages": list(messages),
            "tools": list(tools),
            "tool_choice": "auto",
        }
        attempt = 0
        while True:
            try:
                response = await self._client.post("chat/completions", json=payload)
            except httpx2.TimeoutException as exc:
                # Без повтора: каждая попытка ждала бы LLM_TIMEOUT_SECONDS целиком.
                raise LlmError(f"провайдер недоступен ({type(exc).__name__})") from exc
            except httpx2.HTTPError as exc:
                delay = _delay(attempt, None)
                if delay is None:
                    raise LlmError(f"провайдер недоступен ({type(exc).__name__})") from exc
                failure = type(exc).__name__
            else:
                if response.status_code == 200:
                    break
                delay = _delay(attempt, response) if _retryable(response) else None
                if delay is None:
                    # Без тела ответа: в нём может быть эхо запроса.
                    raise LlmError(f"провайдер вернул HTTP {response.status_code}")
                failure = str(response.status_code)
            attempt += 1
            _log.warning("llm_retry", attempt=attempt, failure=failure, delay=delay)
            await self._sleep(delay)
        try:
            return _reply(response.json())
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            RecursionError,
        ) as exc:
            raise LlmError("непонятный ответ провайдера") from exc


def _retryable(response: httpx2.Response) -> bool:
    if response.status_code in RETRY_STATUSES:
        return True
    if response.status_code != 400:
        return False
    # Groq: модель сгенерировала негодный вызов инструмента, повтор даёт новую генерацию.
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return False
    return isinstance(error, dict) and error.get("code") == "tool_use_failed"


def _delay(attempt: int, response: httpx2.Response | None) -> float | None:
    """Пауза перед повтором; None — не повторять."""
    if attempt >= len(BACKOFF_SECONDS):
        return None
    raw = response.headers.get("retry-after") if response is not None else None
    if raw is None:
        return BACKOFF_SECONDS[attempt]
    try:
        seconds = float(raw)
    except ValueError:
        return BACKOFF_SECONDS[attempt]
    if not 0 <= seconds <= MAX_RETRY_AFTER_SECONDS:
        return None
    return seconds


def _reply(body: Any) -> LlmReply:
    message = body["choices"][0]["message"]
    content = message.get("content")
    calls = tuple(
        ToolCall(
            id=str(raw["id"]),
            name=str(raw["function"]["name"]),
            arguments=str(raw["function"].get("arguments") or ""),
            extra=raw["extra_content"] if isinstance(raw.get("extra_content"), dict) else None,
        )
        for raw in message.get("tool_calls") or []
    )
    return LlmReply(content=content if isinstance(content, str) else None, tool_calls=calls)
