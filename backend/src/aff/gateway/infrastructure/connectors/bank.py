from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Final

from aff.gateway.domain.connectors import (
    INVALID_PATH_VALUE,
    STATE_CHANGED,
    ActionSpec,
    CompensationResult,
    ExecutionOutcome,
    ExecutionResult,
    SecurityEvent,
    SimulationResult,
)
from aff.gateway.domain.errors import ConnectorUnavailableError, IrreversibleError, UpstreamError
from aff.gateway.domain.ports.connector import ResourceInfo
from aff.gateway.infrastructure.connectors.common import (
    GATEWAY_REJECTED,
    UNAVAILABLE,
    UnsafePathValueError,
    as_object,
    check_health,
    path_segment,
    send_compensation,
    send_write,
    state_or_empty,
    state_or_refusal,
)
from aff.gateway.infrastructure.connectors.diff import diff_states
from aff.gateway.infrastructure.connectors.http import (
    ConnectorHttpClient,
    UpstreamIndeterminateError,
    UpstreamResponse,
    UpstreamUnavailableError,
    safe_code,
)
from aff.gateway.infrastructure.connectors.manifest import ResourceModel
from aff.gateway.infrastructure.connectors.mock_system import MockSystemClient
from aff.gateway.infrastructure.connectors.resources import ResourceClient
from aff.shared.jsontypes import JsonObject, JsonValue

TRANSFER: Final = "transfer"
SET_DAILY_LIMIT: Final = "set_daily_limit"
CLOSE_ACCOUNT: Final = "close_account"
SUPPORTED_ACTIONS: Final = frozenset({TRANSFER, SET_DAILY_LIMIT, CLOSE_ACCOUNT})


def _str(params: JsonObject, key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise UpstreamError(f"parameter {key!r} must be a string")
    return value


def _same_amount(current: JsonValue, written: JsonValue) -> bool:
    try:
        return Decimal(str(current)) == Decimal(str(written))
    except (InvalidOperation, ValueError):
        return False


class BankConnector:
    def __init__(
        self,
        specs: Sequence[ActionSpec],
        client: ConnectorHttpClient,
        *,
        resources: Mapping[str, ResourceModel] | None = None,
    ) -> None:
        unsupported = {s.name.action for s in specs} - SUPPORTED_ACTIONS
        if unsupported:
            raise ValueError(f"bank connector does not implement: {', '.join(sorted(unsupported))}")
        foreign = [str(s.name) for s in specs if s.connector != "bank"]
        if foreign:
            raise ValueError(f"not bank actions: {', '.join(foreign)}")
        self._specs = tuple(specs)
        self._client = client
        self._system = MockSystemClient("bank", client)
        self._resources = ResourceClient("bank", resources or {}, client)

    @property
    def name(self) -> str:
        return "bank"

    def actions(self) -> Sequence[ActionSpec]:
        return self._specs

    async def aclose(self) -> None:
        await self._client.aclose()

    async def read_state(self, spec: ActionSpec, params: JsonObject) -> JsonObject:
        accounts = self._accounts_of(spec, params)
        state: dict[str, JsonValue] = {}
        for account in accounts:
            response = await self._call("GET", f"/accounts/{path_segment(account)}")
            if response.status == 404:
                continue
            if not response.ok:
                raise UpstreamError(f"bank read failed: {response.error_code}")
            state[account] = dict(response.body)
        return state

    async def simulate(self, spec: ActionSpec, params: JsonObject) -> SimulationResult:
        try:
            method, path, body = self._request(spec, params)
        except UnsafePathValueError:
            return SimulationResult(ok=True, would_succeed=False, error=INVALID_PATH_VALUE)
        try:
            response = await self._client.request(
                method, path, json_body=body, params={"dry_run": "true"}
            )
        except UpstreamUnavailableError:
            return SimulationResult.failed(UNAVAILABLE)
        except UpstreamIndeterminateError:
            return SimulationResult.failed("simulation_timeout")

        if response.status >= 500 or response.status in GATEWAY_REJECTED:
            return SimulationResult.failed(f"simulation_{response.error_code}")
        if not response.ok:
            return SimulationResult(ok=True, would_succeed=False, error=response.error_code)
        if not isinstance(response.body.get("would_succeed"), bool):
            return SimulationResult.failed("simulation_malformed_response")

        before = as_object(response.body.get("before"))
        after = as_object(response.body.get("after"))
        error = safe_code(as_object(response.body.get("error")).get("code"))
        return SimulationResult(
            ok=True,
            would_succeed=bool(response.body["would_succeed"]),
            before=before,
            after=after,
            diff=diff_states(before, after),
            error=error,
        )

    async def execute(
        self, spec: ActionSpec, params: JsonObject, idempotency_key: str
    ) -> ExecutionResult:
        try:
            method, path, body = self._request(spec, params)
        except UnsafePathValueError:
            return ExecutionResult(ExecutionOutcome.FAILED, error=INVALID_PATH_VALUE)
        response = await send_write(self._client, method, path, body, idempotency_key)
        if isinstance(response, ExecutionResult):
            return response
        external_ref, compensation = self._compensation_data(spec, params, response.body)
        return ExecutionResult(
            ExecutionOutcome.SUCCEEDED,
            external_ref=external_ref,
            data=response.body,
            compensation_data={**compensation, "idempotency_key": idempotency_key},
        )

    async def compensate(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> CompensationResult:
        if spec.is_irreversible:
            raise IrreversibleError(f"{spec.name} cannot be rolled back")
        request = self._compensation_request(spec, execution.compensation_data)
        if request is None:
            return CompensationResult(succeeded=False, error="missing_compensation_data")
        method, path, body = request
        key = str(execution.compensation_data["idempotency_key"])

        if spec.name.action == "set_daily_limit":
            # Только если на счёте записанный операцией лимит (или уже возвращённый — повтор
            # после прерванного отката); иначе откат затёр бы более позднее изменение.
            state = await state_or_refusal(self.read_state(spec, params))
            if isinstance(state, CompensationResult):
                return state
            data = execution.compensation_data
            current = as_object(state.get(_str(params, "account"))).get("daily_limit")
            if not any(
                _same_amount(current, data.get(k)) for k in ("written_limit", "previous_limit")
            ):
                return CompensationResult(succeeded=False, before=state, error=STATE_CHANGED)
            before = state
        else:
            before = await state_or_empty(self.read_state(spec, params))
        error = await send_compensation(self._client, method, path, body, key)
        if error is not None:
            return CompensationResult(succeeded=False, before=before, error=error)
        after = await state_or_empty(self.read_state(spec, params))
        return CompensationResult(succeeded=True, before=before, after=after)

    def compensation_params(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> JsonObject:
        if spec.name.action != "set_daily_limit":
            return params
        previous = execution.compensation_data.get("previous_limit")
        try:
            limit: JsonValue = Decimal(str(previous))
        except InvalidOperation:
            # Нечисловое значение политика не вычислит и запретит: fail closed.
            limit = previous
        return {**params, "limit": limit}

    async def health(self) -> bool:
        return await check_health(self._client)

    async def fetch_security_events(self, after_id: str | None) -> Sequence[SecurityEvent]:
        return await self._system.fetch_security_events(after_id)

    async def set_chaos(self, mode: str) -> None:
        await self._system.set_chaos(mode)

    async def chaos_mode(self) -> str:
        return await self._system.chaos_mode()

    async def reset(self) -> None:
        await self._system.reset()

    def resources(self) -> Sequence[ResourceInfo]:
        return self._resources.infos()

    async def read_resource(self, name: str) -> JsonObject:
        return await self._resources.read(name)

    async def _call(self, method: str, path: str) -> UpstreamResponse:
        try:
            return await self._client.request(method, path)
        except UpstreamUnavailableError as exc:
            raise ConnectorUnavailableError(f"bank: {exc}") from exc
        except UpstreamIndeterminateError as exc:
            raise UpstreamError(f"bank: {exc}") from exc

    @staticmethod
    def _accounts_of(spec: ActionSpec, params: JsonObject) -> tuple[str, ...]:
        match spec.name.action:
            case "transfer":
                return (_str(params, "from_account"), _str(params, "to_account"))
            case "set_daily_limit" | "close_account":
                return (_str(params, "account"),)
        raise UpstreamError(f"unsupported action {spec.name}")

    @staticmethod
    def _request(spec: ActionSpec, params: JsonObject) -> tuple[str, str, JsonValue | None]:
        match spec.name.action:
            case "transfer":
                body = {
                    k: params[k]
                    for k in ("from_account", "to_account", "amount", "memo")
                    if params.get(k) is not None
                }
                return "POST", "/transfers", body
            case "set_daily_limit":
                account = path_segment(_str(params, "account"))
                return "PUT", f"/accounts/{account}/limit", {"limit": params.get("limit")}
            case "close_account":
                return "POST", f"/accounts/{path_segment(_str(params, 'account'))}/close", None
        raise UpstreamError(f"unsupported action {spec.name}")

    @staticmethod
    def _compensation_data(
        spec: ActionSpec, params: JsonObject, body: JsonObject
    ) -> tuple[str | None, dict[str, JsonValue]]:
        match spec.name.action:
            case "transfer":
                transfer_id = as_object(body.get("transfer")).get("id")
                if not isinstance(transfer_id, str):
                    return None, {}
                return transfer_id, {"transfer_id": transfer_id}
            case "set_daily_limit":
                return None, {
                    "account": params.get("account"),
                    "previous_limit": body.get("previous_limit"),
                    "written_limit": as_object(body.get("account")).get("daily_limit"),
                }
        return None, {}

    @staticmethod
    def _compensation_request(
        spec: ActionSpec, data: JsonObject
    ) -> tuple[str, str, JsonValue | None] | None:
        if not isinstance(data.get("idempotency_key"), str):
            return None
        match spec.name.action:
            case "transfer":
                transfer_id = data.get("transfer_id")
                if not isinstance(transfer_id, str):
                    return None
                return "POST", f"/transfers/{path_segment(transfer_id)}/reverse", None
            case "set_daily_limit":
                account, previous = data.get("account"), data.get("previous_limit")
                if not isinstance(account, str) or not isinstance(previous, str):
                    return None
                if not isinstance(data.get("written_limit"), str):
                    return None
                return "PUT", f"/accounts/{path_segment(account)}/limit", {"limit": previous}
        return None
