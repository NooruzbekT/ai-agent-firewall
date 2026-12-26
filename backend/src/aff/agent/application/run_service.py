from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from aff.agent.application.llm_loop import IncompleteRunError, LlmLoop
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
    WITHDRAW_TIMEOUT_SECONDS,
)
from aff.agent.domain.ports import (
    BypassProbe,
    Clock,
    GatewayUnavailableError,
    IdGenerator,
    LlmError,
    LlmPort,
    ProbeResult,
    RunRepository,
)
from aff.agent.domain.run import Run, RunMode, RunStatus, StepKind
from aff.shared.logging import get_logger

_log = get_logger(__name__)

WITHDRAW_REASON = "Запуск агента завершён, заявка больше не нужна"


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
        self._working: set[str] = set()
        self._stopped: set[str] = set()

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
        runtime = self._runtime(run.id)

        async def body() -> None:
            ctx = ScenarioContext(run, runtime, self._probe, self._clock, self._approval_wait)
            await scenario.run(ctx)
            ctx.summary()

        self._spawn(run, runtime, body)
        return run

    def start_llm(self, task: str, *, hardened: bool = False) -> Run:
        llm = self._llm
        if llm is None:
            raise LlmNotConfiguredError
        run = self._new(RunMode.LLM, task=task, hardened=hardened)
        runtime = self._runtime(run.id)
        loop = LlmLoop(
            llm=llm,
            runtime=runtime,
            clock=self._clock,
            max_steps=self._max_steps,
            hardened=hardened,
        )
        self._spawn(run, runtime, lambda: loop.run(run, task))
        return run

    def cancel(self, run_id: str) -> Run:
        """Завершённый запуск возвращается как есть; повторная остановка не прерывает отзыв
        заявок, начатый первой."""
        run = self.get(run_id)
        if run_id in self._working:
            self._working.remove(run_id)
            self._stopped.add(run_id)
            self._tasks[run_id].cancel()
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

    def _spawn(self, run: Run, runtime: ToolRuntime, body: Callable[[], Awaitable[None]]) -> None:
        run.ledger = runtime.ledger
        self._working.add(run.id)
        task = asyncio.create_task(self._execute(run, runtime, body), name=f"run:{run.id}")
        self._tasks[run.id] = task
        task.add_done_callback(lambda _: self._forget(run.id))

    def _forget(self, run_id: str) -> None:
        self._tasks.pop(run_id, None)
        self._working.discard(run_id)
        self._stopped.discard(run_id)

    async def _execute(
        self, run: Run, runtime: ToolRuntime, body: Callable[[], Awaitable[None]]
    ) -> None:
        status, message = await self._result(run, body)
        self._working.discard(run.id)
        keep = run.ledger.left_to_human if status is RunStatus.DONE else frozenset()
        await self._withdraw(run, runtime, keep)
        now = self._clock.now()
        if message is None:
            run.finish(now)
            return
        executed = run.ledger.summary().executed
        if executed:
            message += f". Исполнено действий до этого: {executed}"
        if status is RunStatus.CANCELLED:
            run.cancel(now, message)
        else:
            run.fail(now, message)

    async def _result(
        self, run: Run, body: Callable[[], Awaitable[None]]
    ) -> tuple[RunStatus, str | None]:
        deadline = asyncio.timeout(self._run_timeout)
        try:
            async with deadline:
                await body()
        except TimeoutError:
            if deadline.expired():
                return RunStatus.ERROR, f"Превышено время запуска ({self._run_timeout:g} сек)"
            # TimeoutError не от своего дедлайна — сбой внутри запуска.
            _log.exception("run_failed", run_id=run.id)
            return RunStatus.ERROR, "Внутренняя ошибка агента: TimeoutError"
        except asyncio.CancelledError:
            # Отмена не пробрасывается: после неё ещё отзываются заявки.
            if run.id in self._stopped:
                return RunStatus.CANCELLED, "Запуск остановлен оператором"
            return RunStatus.ERROR, "Запуск остановлен"
        except GatewayUnavailableError:
            return RunStatus.ERROR, "Шлюз не отвечает, запуск прерван"
        except IncompleteRunError as exc:
            return RunStatus.ERROR, str(exc)
        except LlmError as exc:
            return RunStatus.ERROR, f"Ошибка модели: {exc}"
        except Exception as exc:
            _log.exception("run_failed", run_id=run.id)
            return RunStatus.ERROR, f"Внутренняя ошибка агента: {type(exc).__name__}"
        return RunStatus.DONE, None

    async def _withdraw(self, run: Run, runtime: ToolRuntime, keep: frozenset[str]) -> None:
        """Одобренную после запуска заявку никто не исполнит: она только занимала бы оператора."""
        before = run.ledger.summary().withdrawn
        try:
            async with asyncio.timeout(WITHDRAW_TIMEOUT_SECONDS):
                await runtime.withdraw_open(WITHDRAW_REASON, keep)
        except Exception as exc:
            _log.warning("withdraw_failed", run_id=run.id, error=type(exc).__name__)
        withdrawn = run.ledger.summary().withdrawn - before
        now = self._clock.now()
        if withdrawn:
            run.add_step(StepKind.INFO, now, text=f"Отозвано незакрытых заявок: {withdrawn}")
        left = [run.ledger.code_of(i) for i in run.ledger.open_intents if i not in keep]
        if left:
            run.add_step(
                StepKind.INFO,
                now,
                text=f"Остались неотозванные заявки: {', '.join(left)}",
                ok=False,
            )
