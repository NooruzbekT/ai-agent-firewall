from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Response, status

from aff.gateway.application.catalog import ACTIONS_ENDPOINT, TOOLS_ENDPOINT
from aff.gateway.application.dto import ExecuteCommand, PreviewCommand
from aff.gateway.application.intents import cancel, execute, get, preview
from aff.gateway.application.operations import rollback
from aff.gateway.application.reads import read_resource
from aff.gateway.domain.value_objects.enums import OperationStatus
from aff.gateway.presentation.http.deps import AgentDep, ServicesDep
from aff.gateway.presentation.http.schemas.catalog import (
    ActionsResponse,
    ActionView,
    ResourceResponse,
    ToolsResponse,
    ToolView,
)
from aff.gateway.presentation.http.schemas.convert import jsonable
from aff.gateway.presentation.http.schemas.errors import ErrorView
from aff.gateway.presentation.http.schemas.intents import (
    CancelRequest,
    ExecuteRequest,
    ExecuteResponse,
    OperationView,
    PreviewRequest,
    PreviewResponse,
    RollbackResponse,
)

IntentId = Annotated[str, Path(min_length=1, max_length=64)]
OperationId = Annotated[str, Path(min_length=1, max_length=64)]
Name = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{0,63}$")]

router = APIRouter(
    prefix="/v1",
    tags=["agent"],
    responses={
        401: {"model": ErrorView},
        403: {"model": ErrorView},
        404: {"model": ErrorView},
        409: {"model": ErrorView},
        422: {"model": ErrorView},
        429: {"model": ErrorView},
        502: {"model": ErrorView},
    },
)


@router.post("/intents/preview", name=preview.ENDPOINT)
async def preview_intent(
    body: PreviewRequest, agent: AgentDep, services: ServicesDep
) -> PreviewResponse:
    command = PreviewCommand(action=body.action, params=body.params, reason=body.reason)
    return PreviewResponse.of(await services.preview_intent(agent, command))


@router.get("/intents/{intent_id}", name=get.ENDPOINT)
async def get_intent(
    intent_id: IntentId, agent: AgentDep, services: ServicesDep
) -> PreviewResponse:
    return PreviewResponse.of(await services.get_intent(agent, intent_id))


@router.post("/intents/{intent_id}/cancel", name=cancel.ENDPOINT)
async def cancel_intent(
    intent_id: IntentId, agent: AgentDep, services: ServicesDep, body: CancelRequest | None = None
) -> PreviewResponse:
    reason = body.reason if body is not None else None
    return PreviewResponse.of(await services.cancel_intent(agent, intent_id, reason))


@router.post(
    "/intents/{intent_id}/execute",
    name=execute.ENDPOINT,
    responses={202: {"model": ExecuteResponse, "description": "Outcome not confirmed yet"}},
)
async def execute_intent(
    intent_id: IntentId,
    body: ExecuteRequest,
    agent: AgentDep,
    services: ServicesDep,
    response: Response,
) -> ExecuteResponse:
    command = ExecuteCommand(
        intent_id=intent_id, token=body.token or "", action=body.action, params=body.params
    )
    result = await services.execute_intent(agent, command)
    if result.operation.status is OperationStatus.UNKNOWN:
        response.status_code = status.HTTP_202_ACCEPTED
    return ExecuteResponse(operation=OperationView.of(result.operation, result.agent_fields))


@router.post("/operations/{operation_id}/rollback", name=rollback.ENDPOINT)
async def rollback_operation(
    operation_id: OperationId, agent: AgentDep, services: ServicesDep
) -> RollbackResponse:
    result = await services.rollback_operation.for_agent(agent, operation_id)
    return RollbackResponse(operation=OperationView.of(result.operation, result.agent_fields))


@router.get("/actions", name=ACTIONS_ENDPOINT)
async def list_actions(agent: AgentDep, services: ServicesDep) -> ActionsResponse:
    actions = await services.catalog.list_actions(agent)
    return ActionsResponse(items=[ActionView.of(info) for info in actions])


@router.get("/tools", name=TOOLS_ENDPOINT)
async def list_tools(agent: AgentDep, services: ServicesDep) -> ToolsResponse:
    tools = await services.catalog.list_tools(agent)
    return ToolsResponse(tools=[ToolView.model_validate(tool) for tool in tools])


@router.get("/read/{connector}/{resource}", name=read_resource.ENDPOINT)
async def read(
    connector: Name, resource: Name, agent: AgentDep, services: ServicesDep
) -> ResourceResponse:
    data = await services.read_resource(agent, connector, resource)
    return ResourceResponse(connector=connector, resource=resource, data=jsonable(data))
