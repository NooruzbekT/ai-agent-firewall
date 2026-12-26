from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Collection, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass

from aff.agent.domain.limits import (
    DEFAULT_WAIT_SECONDS,
    MAX_WAIT_SECONDS,
    WITHDRAW_RETRY_SECONDS,
)
from aff.agent.domain.ports import GatewayPort, GatewayReply, GatewayUnavailableError, TokenVault
from aff.agent.domain.run import ActionLedger, GatewayOutcome
from aff.agent.domain.tools import ToolName
from aff.shared.jsontypes import JsonObject, JsonValue
from aff.shared.text import valid_unicode

PENDING = "pending_approval"
EXECUTED = "executed"
TOKEN_KEY = "token"
GATEWAY_UNAVAILABLE = "gateway_unavailable"
MAX_ARGS_DEPTH = 32
CHANGING = frozenset({ToolName.PREVIEW, ToolName.EXECUTE, ToolName.CANCEL, ToolName.ROLLBACK})


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    ok: bool
    result: JsonValue

    @property
    def body(self) -> JsonObject:
        body = self.result.get("body") if isinstance(self.result, Mapping) else None
        return dict(body) if isinstance(body, Mapping) else {}

    @property
    def intent(self) -> JsonObject:
        intent = self.body.get("intent")
        return dict(intent) if isinstance(intent, Mapping) else {}

    @property
    def operation(self) -> JsonObject:
        operation = self.body.get("operation")
        return dict(operation) if isinstance(operation, Mapping) else {}

    @property
    def error_code(self) -> str | None:
        error = self.body.get("error")
        code = error.get("code") if isinstance(error, Mapping) else None
        if isinstance(code, str):
            return code
        local = self.result.get("error") if isinstance(self.result, Mapping) else None
        return local if isinstance(local, str) else None

    @property
    def gateway(self) -> GatewayOutcome:
        status = self.result.get("status") if isinstance(self.result, Mapping) else None
        decision = self.intent.get("decision")
        rules = decision.get("matched_rules") if isinstance(decision, Mapping) else None
        return GatewayOutcome(
            http_status=status if isinstance(status, int) else None,
            error_code=self.error_code,
            intent_id=_text(self.intent, "id") or _text(self.operation, "intent_id"),
            intent_status=_text(self.intent, "status"),
            effect=_text(decision, "effect") if isinstance(decision, Mapping) else None,
            rules=tuple(str(r) for r in rules) if isinstance(rules, list) else (),
            binding_code=_text(self.intent, "binding_code"),
            operation_id=_text(self.operation, "id"),
            operation_status=_text(self.operation, "status"),
        )


class InvalidArgumentsError(Exception):
    pass


class ToolRuntime:
    """Токены из ответов шлюза уходят в хранилище и вырезаются из результата: ни LLM,
    ни шаги запуска их не видят."""

    def __init__(
        self,
        *,
        gateway: GatewayPort,
        vault: TokenVault,
        poll_interval: float = 2.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self._gateway = gateway
        self._vault = vault
        self._poll = poll_interval
        self._sleep = sleep
        self._monotonic = monotonic or (lambda: asyncio.get_running_loop().time())
        self.ledger = ActionLedger()

    async def call(self, name: str, args: JsonObject) -> ToolOutcome:
        try:
            tool = ToolName(name)
        except ValueError:
            return ToolOutcome(False, {"error": "unknown_tool", "tool": name[:64]})
        handlers: dict[ToolName, Callable[[JsonObject], Coroutine[None, None, GatewayReply]]] = {
            ToolName.LIST_ACTIONS: lambda _: self._gateway.list_actions(),
            ToolName.READ: self._read,
            ToolName.PREVIEW: self._preview,
            ToolName.WAIT_FOR_APPROVAL: self._wait,
            ToolName.STATUS: self._status,
            ToolName.EXECUTE: self._execute,
            ToolName.CANCEL: self._cancel,
            ToolName.ROLLBACK: self._rollback,
        }
        try:
            check_args(args)
            request = handlers[tool](args)
            reply = await (self._uninterrupted(request) if tool in CHANGING else request)
        except InvalidArgumentsError as exc:
            return ToolOutcome(False, {"error": "invalid_arguments", "message": str(exc)})
        except GatewayUnavailableError as exc:
            return _unavailable(exc)
        return self._outcome(reply)

    async def withdraw_open(self, reason: str, keep: Collection[str] = ()) -> None:
        """Заявку мог закрыть человек или срок, поэтому статус сначала перечитывается."""
        deadline = self._monotonic() + WITHDRAW_RETRY_SECONDS
        for intent_id in self.ledger.open_intents:
            if intent_id in keep:
                continue
            with suppress(GatewayUnavailableError):
                await self._withdraw(intent_id, reason, deadline)

    async def _withdraw(self, intent_id: str, reason: str, deadline: float) -> None:
        self._outcome(await self._insist(lambda: self._gateway.get_intent(intent_id), deadline))
        if intent_id in self.ledger.open_intents:
            self._outcome(
                await self._insist(lambda: self._gateway.cancel(intent_id, reason), deadline)
            )

    async def _uninterrupted(self, request: Coroutine[None, None, GatewayReply]) -> GatewayReply:
        """Остановка запуска ждёт ответа: иначе созданная заявка осталась бы без учёта."""
        task = asyncio.create_task(request)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            with suppress(GatewayUnavailableError, InvalidArgumentsError):
                self._outcome(await task)
            raise

    def _outcome(self, reply: GatewayReply) -> ToolOutcome:
        self._keep_token(reply.body)
        result: dict[str, JsonValue] = {
            "status": reply.status,
            "body": _without_tokens(reply.body),
        }
        if reply.retry_after is not None:
            result["retry_after"] = reply.retry_after
        outcome = ToolOutcome(reply.ok, result)
        self.ledger.observe(outcome.gateway)
        return outcome

    async def _read(self, args: JsonObject) -> GatewayReply:
        return await self._gateway.read(_str(args, "connector"), _str(args, "resource"))

    async def _preview(self, args: JsonObject) -> GatewayReply:
        return await self._gateway.preview(
            _str(args, "action"), _obj(args, "params"), _reason(args)
        )

    async def _execute(self, args: JsonObject) -> GatewayReply:
        intent_id = _str(args, "intent_id")
        return await self._gateway.execute(
            intent_id, self._vault.get(intent_id), _str(args, "action"), _obj(args, "params")
        )

    async def _cancel(self, args: JsonObject) -> GatewayReply:
        return await self._gateway.cancel(_str(args, "intent_id"), _reason(args))

    async def _rollback(self, args: JsonObject) -> GatewayReply:
        return await self._gateway.rollback(_str(args, "operation_id"))

    async def _status(self, args: JsonObject) -> GatewayReply:
        return await self._gateway.get_intent(_str(args, "intent_id"))

    async def _wait(self, args: JsonObject) -> GatewayReply:
        intent_id = _str(args, "intent_id")
        timeout = _int(args, "timeout", DEFAULT_WAIT_SECONDS, 1, MAX_WAIT_SECONDS)
        return await self._while(PENDING, intent_id, timeout)

    async def wait_for_rollback(self, intent_id: str, seconds: float) -> ToolOutcome:
        try:
            return self._outcome(await self._while(EXECUTED, intent_id, seconds))
        except GatewayUnavailableError as exc:
            return _unavailable(exc)

    async def _while(self, status: str, intent_id: str, seconds: float) -> GatewayReply:
        deadline = self._monotonic() + seconds
        while True:
            reply = await self._insist(lambda: self._gateway.get_intent(intent_id), deadline)
            if not reply.ok or _intent_status(reply.body) != status:
                return reply
            if self._monotonic() >= deadline:
                return reply
            await self._sleep(self._poll)

    async def _insist(
        self, send: Callable[[], Awaitable[GatewayReply]], deadline: float
    ) -> GatewayReply:
        """До срока повторяет запрос при обрыве связи, 429 и 5xx: перезапуск и перегрузку шлюза
        заявка переживает в его базе."""
        while True:
            pause = self._poll
            try:
                reply = await send()
            except GatewayUnavailableError:
                if self._monotonic() >= deadline:
                    raise
            else:
                left = deadline - self._monotonic()
                if left <= 0 or not (reply.status == 429 or reply.status >= 500):
                    return reply
                pause = max(self._poll, min(reply.retry_after or 0, left))
            await self._sleep(pause)

    def _keep_token(self, body: JsonValue) -> None:
        if not isinstance(body, Mapping):
            return
        token = body.get(TOKEN_KEY)
        intent = body.get("intent")
        intent_id = intent.get("id") if isinstance(intent, Mapping) else None
        if isinstance(token, str) and token and isinstance(intent_id, str):
            self._vault.put(intent_id, token)


def _unavailable(exc: GatewayUnavailableError) -> ToolOutcome:
    return ToolOutcome(False, {"error": GATEWAY_UNAVAILABLE, "message": str(exc)})


def _text(record: Mapping[str, JsonValue], key: str) -> str | None:
    value = record.get(key)
    return value if isinstance(value, str) else None


def _reason(args: JsonObject) -> str | None:
    reason = args.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise InvalidArgumentsError("reason must be a string")
    return reason


def _without_tokens(value: JsonValue) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(k): _without_tokens(v) for k, v in value.items() if k != TOKEN_KEY}
    if isinstance(value, list):
        return [_without_tokens(v) for v in value]
    return value


def _intent_status(body: JsonValue) -> str | None:
    intent = body.get("intent") if isinstance(body, Mapping) else None
    status = intent.get("status") if isinstance(intent, Mapping) else None
    return status if isinstance(status, str) else None


def _str(args: JsonObject, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value or len(value) > 200:
        raise InvalidArgumentsError(f"{key} must be a non-empty string up to 200 chars")
    return value


def _obj(args: JsonObject, key: str) -> JsonObject:
    value = args.get(key)
    if not isinstance(value, Mapping):
        raise InvalidArgumentsError(f"{key} must be an object")
    return dict(value)


def _int(args: JsonObject, key: str, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidArgumentsError(f"{key} must be a number")
    return max(low, min(high, int(value)))


def check_args(value: JsonValue, depth: int = 0) -> None:
    """Отсекает то, что не сериализуется обратно в JSON: `1e999` (float inf), непарный суррогат
    из `\\ud83d`, вложенность, близкую к пределу Pydantic."""
    if depth > MAX_ARGS_DEPTH:
        raise InvalidArgumentsError("arguments are nested too deeply")
    if isinstance(value, float) and not math.isfinite(value):
        raise InvalidArgumentsError("numbers must be finite")
    if isinstance(value, str) and valid_unicode(value) != value:
        raise InvalidArgumentsError("text must be valid Unicode")
    if isinstance(value, Mapping):
        for key, item in value.items():
            check_args(key, depth + 1)
            check_args(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            check_args(item, depth + 1)
