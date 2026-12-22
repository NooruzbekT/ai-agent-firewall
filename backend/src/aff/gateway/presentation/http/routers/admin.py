from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from aff.gateway.application.audit import ADMIN_ACTOR
from aff.gateway.domain.entities.audit_event import AuditEventType
from aff.gateway.domain.ports.repositories import AuditFilter, IntentFilter, OperationFilter
from aff.gateway.domain.value_objects.enums import IntentStatus, OperationStatus
from aff.gateway.presentation.http.deps import AdminServicesDep, RequestIdDep, current_admin
from aff.gateway.presentation.http.schemas.admin import (
    AdminIntentView,
    AuditEventView,
    AuditPage,
    AuditVerifyView,
    ChaosRequest,
    ChaosView,
    ConnectorsResponse,
    ConnectorView,
    IntentsPage,
    OperationsPage,
    PolicyView,
    ResetItemView,
    ResetView,
    SummaryView,
)
from aff.gateway.presentation.http.schemas.errors import ErrorView
from aff.gateway.presentation.http.schemas.intents import (
    IntentView,
    OperationView,
    ReconcileResponse,
    RollbackResponse,
)

Id = Annotated[str, Path(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=64)]
# Наибольшая длина колонок agent_id / action / id в БД.
MAX_FILTER = 128
Text = Annotated[str | None, Query(max_length=MAX_FILTER)]

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(current_admin)],
    responses={
        401: {"model": ErrorView},
        403: {"model": ErrorView},
        404: {"model": ErrorView},
        409: {"model": ErrorView},
        422: {"model": ErrorView},
        502: {"model": ErrorView},
    },
)


@router.get("/summary")
async def get_summary(services: AdminServicesDep) -> SummaryView:
    return SummaryView.of(await services.get_summary())


@router.get("/intents")
async def list_intents(
    services: AdminServicesDep,
    status: Annotated[list[IntentStatus] | None, Query()] = None,
    agent_id: Text = None,
    action: Text = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> IntentsPage:
    flt = IntentFilter(statuses=tuple(status or ()), agent_id=agent_id, action=action)
    page = await services.admin_queries.list_intents(flt, cursor, limit)
    return IntentsPage(items=[IntentView.of(i) for i in page.items], next_cursor=page.next_cursor)


@router.get("/intents/{intent_id}")
async def get_intent(intent_id: Id, services: AdminServicesDep) -> AdminIntentView:
    return AdminIntentView.of(await services.admin_queries.get_intent(intent_id))


@router.post("/intents/{intent_id}/approve")
async def approve_intent(
    intent_id: Id, services: AdminServicesDep, request_id: RequestIdDep
) -> AdminIntentView:
    result = await services.approve_intent(intent_id, by=ADMIN_ACTOR, request_id=request_id)
    return AdminIntentView(intent=IntentView.of(result.intent))


@router.post("/intents/{intent_id}/reject")
async def reject_intent(
    intent_id: Id, services: AdminServicesDep, request_id: RequestIdDep
) -> AdminIntentView:
    result = await services.reject_intent(intent_id, by=ADMIN_ACTOR, request_id=request_id)
    return AdminIntentView(intent=IntentView.of(result.intent))


@router.post("/intents/{intent_id}/revoke")
async def revoke_intent(
    intent_id: Id, services: AdminServicesDep, request_id: RequestIdDep
) -> AdminIntentView:
    result = await services.revoke_intent(intent_id, by=ADMIN_ACTOR, request_id=request_id)
    return AdminIntentView(intent=IntentView.of(result.intent))


@router.get("/operations")
async def list_operations(
    services: AdminServicesDep,
    status: Annotated[list[OperationStatus] | None, Query()] = None,
    action: Text = None,
    intent_id: Text = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> OperationsPage:
    flt = OperationFilter(statuses=tuple(status or ()), action=action, intent_id=intent_id)
    page = await services.admin_queries.list_operations(flt, cursor, limit)
    return OperationsPage(
        items=[OperationView.of(o) for o in page.items], next_cursor=page.next_cursor
    )


@router.post("/operations/{operation_id}/rollback")
async def rollback_operation(
    operation_id: Id, services: AdminServicesDep, request_id: RequestIdDep
) -> RollbackResponse:
    operation = await services.rollback_operation.for_admin(
        operation_id, by=ADMIN_ACTOR, request_id=request_id
    )
    return RollbackResponse(operation=OperationView.of(operation))


@router.post(
    "/operations/{operation_id}/reconcile",
    responses={202: {"model": ReconcileResponse, "description": "Outcome still not confirmed"}},
)
async def reconcile_operation(
    operation_id: Id, services: AdminServicesDep, request_id: RequestIdDep, response: Response
) -> ReconcileResponse:
    operation = await services.reconcile_operation(
        operation_id, by=ADMIN_ACTOR, request_id=request_id
    )
    if operation.status is OperationStatus.UNKNOWN:
        response.status_code = status.HTTP_202_ACCEPTED
    return ReconcileResponse(operation=OperationView.of(operation))


@router.get("/audit")
async def list_audit(
    services: AdminServicesDep,
    event: Annotated[list[AuditEventType] | None, Query()] = None,
    intent_id: Text = None,
    agent_id: Text = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> AuditPage:
    flt = AuditFilter(events=tuple(event or ()), intent_id=intent_id, agent_id=agent_id)
    page = await services.admin_queries.list_audit(flt, cursor, limit)
    return AuditPage(items=[AuditEventView.of(r) for r in page.items], next_cursor=page.next_cursor)


@router.get("/audit/verify")
async def verify_audit(services: AdminServicesDep) -> AuditVerifyView:
    return AuditVerifyView.of(await services.admin_queries.verify_audit())


@router.get("/policies")
async def get_policies(services: AdminServicesDep) -> PolicyView:
    return PolicyView.of(services.policy_admin.current())


@router.post("/policies/reload")
async def reload_policies(services: AdminServicesDep, request_id: RequestIdDep) -> PolicyView:
    policy = await services.policy_admin.reload(by=ADMIN_ACTOR, request_id=request_id)
    return PolicyView.of(policy)


@router.get("/connectors")
async def list_connectors(services: AdminServicesDep) -> ConnectorsResponse:
    return ConnectorsResponse(items=[ConnectorView.of(s) for s in await services.list_connectors()])


@router.post("/chaos/{connector}")
async def set_chaos(
    connector: Id, body: ChaosRequest, services: AdminServicesDep, request_id: RequestIdDep
) -> ChaosView:
    await services.demo_control.set_chaos(
        connector, body.mode, by=ADMIN_ACTOR, request_id=request_id
    )
    return ChaosView(connector=connector, mode=body.mode)


@router.post("/reset")
async def reset_demo(services: AdminServicesDep, request_id: RequestIdDep) -> ResetView:
    outcomes = await services.demo_control.reset(by=ADMIN_ACTOR, request_id=request_id)
    return ResetView(
        items=[ResetItemView(connector=o.connector, ok=o.ok, error=o.error) for o in outcomes]
    )
