from __future__ import annotations

from dataclasses import replace
from typing import Annotated, Protocol, cast

from fastapi import Depends, Header, Request

from aff.gateway.application.admin.connectors import ListConnectors
from aff.gateway.application.admin.demo import DemoControl
from aff.gateway.application.admin.policies import PolicyAdmin
from aff.gateway.application.admin.queries import AdminQueries
from aff.gateway.application.admin.summary import GetSummary
from aff.gateway.application.audit import ADMIN_ACTOR
from aff.gateway.application.auth import (
    AdminAuthenticator,
    AgentAuthenticator,
    RecordAgentRequest,
    RecordAuthFailure,
)
from aff.gateway.application.catalog import ActionCatalog
from aff.gateway.application.dto import AgentContext
from aff.gateway.application.intents.cancel import CancelIntent
from aff.gateway.application.intents.decide import ApproveIntent, RejectIntent
from aff.gateway.application.intents.execute import ExecuteIntent
from aff.gateway.application.intents.get import GetIntent
from aff.gateway.application.intents.preview import PreviewIntent
from aff.gateway.application.intents.revoke import RevokeIntent
from aff.gateway.application.metrics import CollectMetrics
from aff.gateway.application.operations.reconcile import ReconcileOperation
from aff.gateway.application.operations.rollback import RollbackOperation
from aff.gateway.application.rate_limit import RequestRateLimit
from aff.gateway.application.readiness import CheckReadiness
from aff.gateway.application.reads.read_resource import ReadResource
from aff.gateway.domain.errors import InvalidParamsError, RateLimitedError, UnauthorizedError
from aff.gateway.presentation.http.middleware import request_id_of
from aff.shared.ids import OPERATOR_NAME
from aff.shared.jsontypes import JsonObject

AGENT_PREFIX = "/v1/"
AGENT_KEY_HEADER = "X-Agent-Key"


class GatewayServices(Protocol):
    """Что HTTP-слою нужно от контейнера (собирается в bootstrap)."""

    @property
    def authenticator(self) -> AgentAuthenticator: ...
    @property
    def record_auth_failure(self) -> RecordAuthFailure: ...
    @property
    def record_agent_request(self) -> RecordAgentRequest: ...
    @property
    def preview_intent(self) -> PreviewIntent: ...
    @property
    def execute_intent(self) -> ExecuteIntent: ...
    @property
    def get_intent(self) -> GetIntent: ...
    @property
    def cancel_intent(self) -> CancelIntent: ...
    @property
    def catalog(self) -> ActionCatalog: ...
    @property
    def rollback_operation(self) -> RollbackOperation: ...
    @property
    def read_resource(self) -> ReadResource: ...
    @property
    def rate_limit(self) -> RequestRateLimit: ...


class AdminServices(Protocol):
    @property
    def admin_authenticator(self) -> AdminAuthenticator: ...
    @property
    def record_auth_failure(self) -> RecordAuthFailure: ...
    @property
    def admin_queries(self) -> AdminQueries: ...
    @property
    def get_summary(self) -> GetSummary: ...
    @property
    def list_connectors(self) -> ListConnectors: ...
    @property
    def demo_control(self) -> DemoControl: ...
    @property
    def policy_admin(self) -> PolicyAdmin: ...
    @property
    def approve_intent(self) -> ApproveIntent: ...
    @property
    def reject_intent(self) -> RejectIntent: ...
    @property
    def revoke_intent(self) -> RevokeIntent: ...
    @property
    def rollback_operation(self) -> RollbackOperation: ...
    @property
    def reconcile_operation(self) -> ReconcileOperation: ...
    @property
    def rate_limit(self) -> RequestRateLimit: ...
    @property
    def check_readiness(self) -> CheckReadiness: ...
    @property
    def collect_metrics(self) -> CollectMetrics: ...


def get_services(request: Request) -> GatewayServices:
    return cast("GatewayServices", request.app.state.container)


def get_admin_services(request: Request) -> AdminServices:
    return cast("AdminServices", request.app.state.container)


ServicesDep = Annotated[GatewayServices, Depends(get_services)]


async def authenticate_agent(
    request: Request, services: GatewayServices, key: str | None
) -> AgentContext | None:
    """None — после записи `auth_failed`; сверх лимита частоты — RateLimitedError."""
    request_id = request_id_of(request.scope)
    agent_id = services.authenticator.authenticate(key)
    agent = AgentContext(agent_id=agent_id, request_id=request_id) if agent_id else None
    await services.rate_limit.admit(agent)
    if agent is not None:
        return agent
    await services.record_auth_failure(
        method=request.method,
        path=request.url.path,
        reason="invalid_api_key" if key else "missing_api_key",
        request_id=request_id,
    )
    return None


async def current_agent(
    request: Request,
    services: ServicesDep,
    x_agent_key: Annotated[str | None, Header()] = None,
    x_agent_session: Annotated[
        str | None, Header(max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    ] = None,
) -> AgentContext:
    agent = await authenticate_agent(request, services, x_agent_key)
    if agent is None:
        raise UnauthorizedError("Missing or invalid X-Agent-Key")
    if x_agent_session is not None:
        agent = replace(agent, session=x_agent_session)
    # Читают обработчики ошибок: они аудируют запросы, отклонённые до use case.
    request.state.agent = agent
    return agent


AgentDep = Annotated[AgentContext, Depends(current_agent)]


async def audit_rejected_call(request: Request, outcome: str, data: JsonObject) -> None:
    """Вызовы агента, отклонённые маршрутизацией или валидацией схемы, — тоже `agent_request`."""
    if not request.url.path.startswith(AGENT_PREFIX):
        return
    services = get_services(request)
    agent = getattr(request.state, "agent", None)
    if not isinstance(agent, AgentContext):
        key = request.headers.get(AGENT_KEY_HEADER)
        try:
            agent = await authenticate_agent(request, services, key)
        except RateLimitedError:
            # Ответ уже выбран (404, 422); отказ учтён в сводке лимита.
            return
        if agent is None:
            return
    route = request.scope.get("route")
    endpoint = getattr(route, "name", None) or request.url.path
    await services.record_agent_request(
        agent,
        endpoint=endpoint,
        outcome=outcome,
        data={"method": request.method, "path": request.url.path, **data},
    )


AdminServicesDep = Annotated[AdminServices, Depends(get_admin_services)]


def current_request_id(request: Request) -> str | None:
    return request_id_of(request.scope)


RequestIdDep = Annotated[str | None, Depends(current_request_id)]


async def current_admin(
    request: Request,
    services: AdminServicesDep,
    x_admin_key: Annotated[str | None, Header()] = None,
    x_operator_name: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> str:
    """Подпись решения. Имя ставит прокси дашборда, верят ему только вместе с ключом."""
    if services.admin_authenticator.authenticate(x_admin_key):
        return _operator_actor(x_operator_name)
    await services.rate_limit.admit(None)
    await services.record_auth_failure(
        method=request.method,
        path=request.url.path,
        reason="invalid_admin_key" if x_admin_key else "missing_admin_key",
        request_id=request_id_of(request.scope),
    )
    raise UnauthorizedError("Missing or invalid X-Admin-Key")


OperatorDep = Annotated[str, Depends(current_admin)]


def _operator_actor(name: str | None) -> str:
    if name is None:
        return ADMIN_ACTOR
    if not OPERATOR_NAME.fullmatch(name):
        raise InvalidParamsError(details={"X-Operator-Name": OPERATOR_NAME.pattern})
    return f"web:{name}"
