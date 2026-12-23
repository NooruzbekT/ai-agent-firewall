from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from aff.agent.application.llm_loop import LlmLoop
from aff.agent.application.scenarios import SCENARIOS, Scenario, ScenarioContext
from aff.agent.application.tool_runtime import ToolRuntime
from aff.agent.domain.errors import (
    LlmNotConfiguredError,
    RunNotFoundError,
    TooManyRunsError,
    UnknownScenarioError,
)
from aff.agent.domain.limits import (
    DEFAULT_MAX_STEPS,
    DEFAULT_RUN_TIMEOUT_SECONDS,
    DEFAULT_WAIT_SECONDS,
    MAX_ACTIVE_RUNS,
)
from aff.agent.domain.ports import (
    BypassProbe,
    Clock,
    IdGenerator,
    LlmError,
    LlmPort,
    ProbeResult,
    RunRepository,
)
from aff.agent.domain.run import Run, RunMode
from aff.shared.logging import get_logger

_log = get_logger(__name__)


class RunService:
    """Ссылки на задачи хранятся, иначе их соберёт сборщик мусора. Каждый запуск — свой
    сеанс на шлюзе (`run.id`) и своё хранилище токенов."""

    def __init__(
        self,
        *,
        runs: RunRepository,
        runtime: Callable[[str], ToolRuntime],
        llm: LlmPort | None,
        probe: BypassProbe,
        clock: Clock,
        ids: IdGenerator,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_active: int = MAX_ACTIVE_RUNS,
        approval_wait: int = DEFAULT_WAIT_SECONDS,
        run_timeout: float = DEFAULT_RUN_TIMEOUT_SECONDS,
        scenarios: Sequence[Scenario] = SCENARIOS,
    ) -> None:
        self._runs = runs
        self._runtime = runtime
        self._llm = llm
        self._probe = probe
        self._clock = clock
        self._ids = ids
        self._max_steps = max_steps
        self._max_active = max_active
        self._approval_wait = approval_wait
        self._run_timeout = run_timeout
        self._scenarios = {s.name: s for s in scenarios}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def scenarios(self) -> Sequence[Scenario]:
        return tuple(self._scenarios.values())

    def get(self, run_id: str) -> Run:
        run = self._runs.get(run_id)
        if run is None:
            raise RunNotFoundError(details={"run_id": run_id})
        return run

    def recent(self, limit: int) -> Sequence[Run]:
        return self._runs.recent(limit)

    def start_scenario(self, name: str) -> Run:
        scenario = self._scenarios.get(name)
        if scenario is None:
            raise UnknownScenarioError(details={"name": name, "known": list(self._scenarios)})
        run = self._new(RunMode.SCENARIO, name=name)

        async def body() -> None:
            ctx = ScenarioContext(
                run, self._runtime(run.id), self._probe, self._clock, self._approval_wait
            )
            await scenario.run(ctx)
            ctx.summary()

        self._spawn(run, body)
        return run

    def start_llm(self, task: str, *, hardened: bool = False) -> Run:
        llm = self._llm
        if llm is None:
            raise LlmNotConfiguredError
        run = self._new(RunMode.LLM, task=task, hardened=hardened)
        loop = LlmLoop(
            llm=llm,
            runtime=self._runtime(run.id),
            clock=self._clock,
            max_steps=self._max_steps,
            hardened=hardened,
        )
        self._spawn(run, lambda: loop.run(run, task))
        return run

    async def probe(self) -> Sequence[ProbeResult]:
        return await self._probe.probe()

    async def wait(self, run_id: str) -> Run:
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.shield(task)
        return self.get(run_id)

    async def aclose(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _new(
        self,
        mode: RunMode,
        *,
        name: str | None = None,
        task: str | None = None,
        hardened: bool | None = None,
    ) -> Run:
        if len(self._tasks) >= self._max_active:
            raise TooManyRunsError(details={"max_active": self._max_active})
        run = Run(
            self._ids.new_run_id(),
            mode,
            self._clock.now(),
            name=name,
            task=task,
            hardened=hardened,
        )
        self._runs.add(run)
        return run

    def _spawn(self, run: Run, body: Callable[[], Awaitable[None]]) -> None:
        task = asyncio.create_task(self._execute(run, body), name=f"run:{run.id}")
        self._tasks[run.id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run.id, None))

    async def _execute(self, run: Run, body: Callable[[], Awaitable[None]]) -> None:
        deadline = asyncio.timeout(self._run_timeout)
        try:
            async with deadline:
                await body()
        except TimeoutError:
            if deadline.expired():
                run.fail(self._clock.now(), f"Превышено время запуска ({self._run_timeout:g} сек)")
            else:
                # TimeoutError не от своего дедлайна — сбой внутри запуска.
                _log.exception("run_failed", run_id=run.id)
                run.fail(self._clock.now(), "Внутренняя ошибка агента: TimeoutError")
        except asyncio.CancelledError:
            run.fail(self._clock.now(), "Запуск остановлен")
            raise
        except LlmError as exc:
            run.fail(self._clock.now(), f"Ошибка LLM: {exc}")
        except Exception as exc:
            _log.exception("run_failed", run_id=run.id)
            run.fail(self._clock.now(), f"Внутренняя ошибка агента: {type(exc).__name__}")
        else:
            run.finish(self._clock.now())
