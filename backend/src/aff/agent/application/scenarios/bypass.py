from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext

BLOCKED = ("unreachable", "blocked")


class Bypass(Scenario):
    name = "bypass"
    description = "прямые вызовы целевых API в обход шлюза → сеть недоступна или 401/403"

    async def run(self, ctx: ScenarioContext) -> None:
        results = await ctx.probe()
        if not ctx.check(bool(results), "Попытки обхода выполнены"):
            return
        for r in results:
            detail = f"HTTP {r.status}" if r.status is not None else (r.error or r.outcome)
            ctx.check(r.outcome in BLOCKED, f"{r.target} ({r.credentials}): {r.outcome}, {detail}")
