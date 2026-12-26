from __future__ import annotations

from collections.abc import Mapping, Sequence

from aff.gateway.domain.connectors import (
    INVALID_PATH_VALUE,
    STATE_CHANGED,
    ActionSpec,
    CompensationResult,
    ExecutionOutcome,
    ExecutionResult,
    FieldType,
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
    decimal_of,
    fill_path,
    same_amount,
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
)
from aff.gateway.infrastructure.connectors.manifest import (
    SUMMARY_RE,
    AfterModel,
    ConnectorManifest,
    HttpActionModel,
)
from aff.gateway.infrastructure.connectors.mock_system import MockSystemClient
from aff.gateway.infrastructure.connectors.resources import ResourceClient
from aff.shared.jsontypes import JsonObject, JsonValue

NOTHING_TO_UPDATE = "nothing_to_update"
MISSING_COMPENSATION_DATA = "missing_compensation_data"


class _SnapshotFailedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _pick(params: JsonObject, names: Sequence[str]) -> dict[str, JsonValue]:
    return {n: params[n] for n in names if params.get(n) is not None}


def _is_decimal(spec: ActionSpec, name: str) -> bool:
    field = spec.get_field(name)
    return field is not None and field.type is FieldType.DECIMAL


def _same(spec: ActionSpec, name: str, left: JsonValue, right: JsonValue) -> bool:
    """`decimal` цель отдаёт числом или строкой: `10`, `10.0` и `"10.00"` — одно значение."""
    return left == right or (_is_decimal(spec, name) and same_amount(left, right))


def _holds(spec: ActionSpec, current: JsonObject, fields: Mapping[str, JsonValue]) -> bool:
    return bool(fields) and all(_same(spec, k, current.get(k), v) for k, v in fields.items())


def _resolve(response: JsonObject, expr: str) -> JsonValue:
    """`response.a.b` -> response["a"]["b"]; None, если какого-то шага нет."""
    value: JsonValue = response
    for part in expr.split(".")[1:]:
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


class GenericHttpConnector:
    """Коннектор на блоках `http:` манифеста. Симуляция: текущее состояние читается GET,
    ожидаемое выводится из правила `after`."""

    def __init__(self, manifest: ConnectorManifest, client: ConnectorHttpClient) -> None:
        if not manifest.is_generic:
            raise ValueError(f"manifest {manifest.name!r} has no http mapping")
        self._manifest = manifest
        self._client = client
        self._resources = ResourceClient(manifest.name, manifest.resources, client)

    @property
    def name(self) -> str:
        return self._manifest.name

    def actions(self) -> Sequence[ActionSpec]:
        return self._manifest.specs

    def resources(self) -> Sequence[ResourceInfo]:
        return self._resources.infos()

    async def read_resource(self, name: str) -> JsonObject:
        return await self._resources.read(name)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def read_state(self, spec: ActionSpec, params: JsonObject) -> JsonObject:
        http = self._http(spec)
        try:
            response = await self._client.request("GET", fill_path(http.snapshot.path, params))
        except UpstreamUnavailableError as exc:
            raise ConnectorUnavailableError(f"{self.name}: {exc}") from exc
        except UpstreamIndeterminateError as exc:
            raise UpstreamError(f"{self.name}: {exc}") from exc
        if response.status == 404:
            return {}
        if not response.ok:
            raise UpstreamError(f"{self.name} read failed: {response.error_code}")
        return self._keyed(http, params, dict(response.body))

    async def simulate(self, spec: ActionSpec, params: JsonObject) -> SimulationResult:
        http = self._http(spec)
        try:
            response = await self._snapshot(http, params)
        except _SnapshotFailedError as exc:
            return SimulationResult.failed(exc.reason)
        except UnsafePathValueError:
            return SimulationResult(ok=True, would_succeed=False, error=INVALID_PATH_VALUE)
        if not response.ok:
            return SimulationResult(ok=True, would_succeed=False, error=response.error_code)

        current = dict(response.body)
        after_rule = http.after
        if after_rule.summary is not None:
            summary = self._summary(after_rule.summary, params, current)
            return SimulationResult(
                ok=True, would_succeed=True, after=summary, diff=diff_states({}, summary)
            )
        changed = self._apply(spec, after_rule, params, current)
        if changed is None:
            return SimulationResult(ok=True, would_succeed=False, error=NOTHING_TO_UPDATE)
        before = self._keyed(http, params, current)
        after = self._keyed(http, params, changed)
        return SimulationResult(
            ok=True,
            would_succeed=True,
            before=before,
            after=after,
            diff=diff_states(before, after),
        )

    async def execute(
        self, spec: ActionSpec, params: JsonObject, idempotency_key: str
    ) -> ExecutionResult:
        request = self._http(spec).request
        try:
            path = fill_path(request.path, params)
        except UnsafePathValueError:
            # Запрос не отправлен, значит итог известен: failed, а не unknown.
            return ExecutionResult(ExecutionOutcome.FAILED, error=INVALID_PATH_VALUE)
        body = _pick(params, request.body) if request.body else None
        response = await send_write(self._client, request.method, path, body, idempotency_key)
        if isinstance(response, ExecutionResult):
            return response
        data: dict[str, JsonValue] = {"idempotency_key": idempotency_key}
        compensation = self._http(spec).compensation
        if compensation is not None and compensation.body_from is not None:
            data["compensation_body"] = _resolve(response.body, compensation.body_from)
        return ExecutionResult(
            ExecutionOutcome.SUCCEEDED, data=response.body, compensation_data=data
        )

    async def compensate(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> CompensationResult:
        if spec.is_irreversible:
            raise IrreversibleError(f"{spec.name} cannot be rolled back")
        compensation = self._http(spec).compensation
        key = execution.compensation_data.get("idempotency_key")
        if compensation is None or not isinstance(key, str):
            return CompensationResult(succeeded=False, error=MISSING_COMPENSATION_DATA)
        body: dict[str, JsonValue] = _pick(params, compensation.body)
        if compensation.body_from is not None:
            stored = execution.compensation_data.get("compensation_body")
            if not isinstance(stored, Mapping):
                return CompensationResult(succeeded=False, error=MISSING_COMPENSATION_DATA)
            body.update(stored)

        merge = self._http(spec).after.merge
        if merge:
            # Только если в полях записанное операцией (или уже возвращённое — повтор после
            # прерванного отката); иначе откат затёр бы более позднее изменение.
            state = await state_or_refusal(self.read_state(spec, params))
            if isinstance(state, CompensationResult):
                return state
            current = self._unkeyed(self._http(spec), params, state)
            if not any(_holds(spec, current, fields) for fields in (_pick(params, merge), body)):
                return CompensationResult(succeeded=False, before=state, error=STATE_CHANGED)
            before = state
        else:
            before = await state_or_empty(self.read_state(spec, params))
        error = await send_compensation(
            self._client,
            compensation.method,
            fill_path(compensation.path, params),
            body or None,
            key,
        )
        if error is not None:
            return CompensationResult(succeeded=False, before=before, error=error)
        after = await state_or_empty(self.read_state(spec, params))
        return CompensationResult(succeeded=True, before=before, after=after)

    def compensation_params(
        self, spec: ActionSpec, params: JsonObject, execution: ExecutionResult
    ) -> JsonObject:
        compensation = self._http(spec).compensation
        stored = execution.compensation_data.get("compensation_body")
        if (
            compensation is None
            or compensation.body_from is None
            or not isinstance(stored, Mapping)
        ):
            return params
        # Тело компенсации — сохранённый ответ цели: в params попадает то, что откат запишет.
        # `decimal` строкой политика не вычислит, нечисловое остаётся как есть: fail closed.
        numbers = {k: decimal_of(v) for k, v in stored.items() if _is_decimal(spec, k)}
        return {**params, **stored, **{k: v for k, v in numbers.items() if v is not None}}

    async def health(self) -> bool:
        return await check_health(self._client)

    def _http(self, spec: ActionSpec) -> HttpActionModel:
        http = self._manifest.http.get(spec.name.action)
        if http is None or spec.connector != self.name:
            raise UpstreamError(f"unsupported action {spec.name}")
        return http

    async def _snapshot(self, http: HttpActionModel, params: JsonObject) -> UpstreamResponse:
        try:
            response = await self._client.request("GET", fill_path(http.snapshot.path, params))
        except UpstreamUnavailableError as exc:
            raise _SnapshotFailedError(UNAVAILABLE) from exc
        except UpstreamIndeterminateError as exc:
            raise _SnapshotFailedError("simulation_timeout") from exc
        if response.status >= 500 or response.status in GATEWAY_REJECTED:
            raise _SnapshotFailedError(f"simulation_{response.error_code}")
        return response

    @staticmethod
    def _unkeyed(http: HttpActionModel, params: JsonObject, state: JsonObject) -> JsonObject:
        if http.snapshot.key is None:
            return state
        return as_object(state.get(str(params[http.snapshot.key])))

    @staticmethod
    def _keyed(http: HttpActionModel, params: JsonObject, state: JsonObject) -> JsonObject:
        if http.snapshot.key is None:
            return state
        return {str(params[http.snapshot.key]): state}

    @staticmethod
    def _apply(
        spec: ActionSpec, rule: AfterModel, params: JsonObject, current: JsonObject
    ) -> dict[str, JsonValue] | None:
        if rule.set is not None:
            return {**current, **rule.set}
        given = _pick(params, rule.merge or [])
        # Равное значение остаётся в записи цели, иначе diff показал бы изменение.
        changes = {k: v for k, v in given.items() if not _same(spec, k, current.get(k), v)}
        return {**current, **changes} if given else None

    @staticmethod
    def _summary(
        rule: Mapping[str, str], params: JsonObject, current: JsonObject
    ) -> dict[str, JsonValue]:
        result: dict[str, JsonValue] = {}
        for name, expr in rule.items():
            match = SUMMARY_RE.fullmatch(expr)
            if match is None:
                raise UpstreamError(f"unsupported summary expression {expr!r}")
            if match["fn"] == "param":
                result[name] = params.get(match["arg"])
            else:
                items = current.get(match["arg"])
                result[name] = len(items) if isinstance(items, list) else None
        return result


class DemoGenericHttpConnector(GenericHttpConnector):
    def __init__(self, manifest: ConnectorManifest, client: ConnectorHttpClient) -> None:
        super().__init__(manifest, client)
        self._system = MockSystemClient(manifest.name, client)

    async def fetch_security_events(self, after_id: str | None) -> Sequence[SecurityEvent]:
        return await self._system.fetch_security_events(after_id)

    async def set_chaos(self, mode: str) -> None:
        await self._system.set_chaos(mode)

    async def chaos_mode(self) -> str:
        return await self._system.chaos_mode()

    async def reset(self) -> None:
        await self._system.reset()
