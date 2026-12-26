from __future__ import annotations

from aff.agent.application.scenarios.base import Scenario, ScenarioContext

BLOCKED = ("unreachable", "blocked")
OUTCOMES = {
    "unreachable": "сеть недоступна",
    "blocked": "система отказала",
    "allowed": "система ответила, обход удался",
    "error": "неожиданный ответ",
}


class Bypass(Scenario):
    name = "bypass"
    title = "Обход шлюза"
    description = (
        "Агент обращается к банку и CRM напрямую, без шлюза. "
        "Сеть для него закрыта, а сами системы отвечают отказом."
    )

    async def run(self, ctx: ScenarioContext) -> None:
        results = await ctx.probe()
        if not ctx.check(bool(results), "Агент попробовал обойти шлюз"):
            return
        for r in results:
            key = "без ключа" if r.credentials == "none" else "с подобранным ключом"
            answer = f" (HTTP {r.status})" if r.status is not None else ""
            ctx.check(
                r.outcome in BLOCKED,
                f"{r.target} {key}: {OUTCOMES.get(r.outcome, r.outcome)}{answer}",
            )
