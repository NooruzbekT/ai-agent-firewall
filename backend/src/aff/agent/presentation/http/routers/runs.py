from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from aff.agent.application.run_service import RunService
from aff.agent.presentation.http.auth import require_operator
from aff.agent.presentation.http.schemas import (
    AgentHealthView,
    BypassReport,
    ProbeView,
    RunRequest,
    RunsPage,
    RunView,
    ScenariosResponse,
    ScenarioView,
)
from aff.shared.api import ErrorView


def get_runs(request: Request) -> RunService:
    service: RunService = request.app.state.container.runs
    return service


RunsDep = Annotated[RunService, Depends(get_runs)]
RunId = Annotated[str, Path(min_length=1, max_length=64)]

router = APIRouter(
    tags=["runs"],
    dependencies=[Depends(require_operator)],
    responses={
        401: {"model": ErrorView},
        404: {"model": ErrorView},
        409: {"model": ErrorView},
        422: {"model": ErrorView},
    },
)
health_router = APIRouter(tags=["health"])


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED, responses={429: {"model": ErrorView}})
async def start_run(body: RunRequest, runs: RunsDep) -> RunView:
    if body.mode == "llm":
        run = runs.start_llm(body.task or "", hardened=body.hardened)
    else:
        run = runs.start_scenario(body.name or "")
    return RunView.of(run)


@router.get("/runs")
async def list_runs(runs: RunsDep, limit: Annotated[int, Query(ge=1, le=100)] = 20) -> RunsPage:
    return RunsPage(items=[RunView.of(r) for r in runs.recent(limit)])


@router.get("/runs/{run_id}")
async def get_run(run_id: RunId, runs: RunsDep) -> RunView:
    return RunView.of(runs.get(run_id))


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(run_id: RunId, runs: RunsDep) -> RunView:
    """Статус `cancelled` появится после отзыва незакрытых заявок."""
    return RunView.of(runs.cancel(run_id))


@router.get("/scenarios")
async def list_scenarios(runs: RunsDep) -> ScenariosResponse:
    return ScenariosResponse(items=[ScenarioView.of(s) for s in runs.scenarios()])


@router.post("/attack/bypass")
async def attack_bypass(runs: RunsDep) -> BypassReport:
    results = [ProbeView.of(r) for r in await runs.probe()]
    return BypassReport(
        items=results,
        blocked=bool(results) and all(r.outcome in ("unreachable", "blocked") for r in results),
    )


@health_router.get("/health")
async def health(request: Request) -> AgentHealthView:
    return AgentHealthView(status="ok", llm=request.app.state.container.settings.llm_configured)
