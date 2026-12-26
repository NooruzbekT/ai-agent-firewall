from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from aff.gateway.presentation.http.deps import AdminServicesDep, current_admin
from aff.gateway.presentation.http.metrics import CONTENT_TYPE, RequestDurations, render

router = APIRouter(tags=["health"])


class HealthView(BaseModel):
    status: Literal["ok"] = "ok"


class ReadyView(BaseModel):
    status: Literal["ready", "not_ready"]


def request_durations(request: Request) -> RequestDurations:
    durations: RequestDurations = request.app.state.request_durations
    return durations


@router.get("/health")
async def health() -> HealthView:
    return HealthView()


@router.get("/ready", include_in_schema=False)
async def ready(services: AdminServicesDep, response: Response) -> ReadyView:
    if await services.check_readiness():
        return ReadyView(status="ready")
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyView(status="not_ready")


@router.get("/metrics", include_in_schema=False, dependencies=[Depends(current_admin)])
async def metrics(
    services: AdminServicesDep, durations: Annotated[RequestDurations, Depends(request_durations)]
) -> Response:
    collected = await services.collect_metrics()
    return Response(render((*collected, durations.metric())), media_type=CONTENT_TYPE)
