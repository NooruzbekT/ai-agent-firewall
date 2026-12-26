from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime
from decimal import Decimal

from aff.gateway.domain.connectors import ActionSpec
from aff.gateway.domain.entities.intent import Intent
from aff.gateway.domain.policy.lint import (
    agent_warnings,
    policy_errors,
    read_warnings,
    schema_warnings,
)
from aff.gateway.domain.policy.model import Policy
from aff.gateway.domain.ports.connector import ConnectorRegistry, ResourceReader
from aff.gateway.domain.ports.policy_source import LoadedPolicy, PolicySource
from aff.gateway.domain.ports.repositories import SpendingFilter
from aff.gateway.domain.ports.uow import UnitOfWork
from aff.gateway.domain.services.policy_recheck import blocking_decision
from aff.gateway.domain.value_objects.action_name import ActionName
from aff.gateway.domain.value_objects.decision import Decision, Effect
from aff.shared.jsontypes import JsonObject

SPENDING_RESET_KEY = "spending_reset:"
PENDING_RESET_KEY = "pending_reset"


def _specs(registry: ConnectorRegistry) -> list[ActionSpec]:
    return [spec for c in registry.all() for spec in c.actions()]


def _resources(registry: ConnectorRegistry) -> list[ActionName]:
    return [
        ActionName(c.name, info.name)
        for c in registry.all()
        if isinstance(c, ResourceReader)
        for info in c.resources()
    ]


async def mark_spending_reset(uow: UnitOfWork, connector: str, at: datetime) -> None:
    """Сброс мока стёр сами операции: лимиты считают только разрешённое позже."""
    await uow.kv.set(SPENDING_RESET_KEY + connector, at.isoformat())


async def mark_pending_reset(uow: UnitOfWork, at: datetime) -> None:
    """Отозванные до сброса заявки больше не занимают место среди открытых."""
    await uow.kv.set(PENDING_RESET_KEY, at.isoformat())


class PolicyHolder:
    """Активная политика; при reload заменяется целиком, читатели не видят смеси."""

    def __init__(
        self,
        source: PolicySource,
        registry: ConnectorRegistry,
        *,
        agents: Collection[str],
        demo_mode: bool = False,
    ) -> None:
        self._source = source
        self._registry = registry
        self._agents = agents
        self._demo_mode = demo_mode
        self._loaded: LoadedPolicy = self._load()

    @property
    def active(self) -> LoadedPolicy:
        """`raw` — текст, из которого получена политика, а не текущее содержимое файла."""
        return self._loaded

    @property
    def current(self) -> Policy:
        return self._loaded.policy

    def warnings(self) -> tuple[str, ...]:
        policy = self.current
        return (
            schema_warnings(policy, _specs(self._registry))
            + read_warnings(policy, _resources(self._registry))
            + agent_warnings(policy, self._agents)
        )

    def reload(self) -> LoadedPolicy:
        """ValueError — политика не читается или невалидна; активная остаётся."""
        self._loaded = self._load()
        return self._loaded

    def _load(self) -> LoadedPolicy:
        loaded = self._source.load()
        errors = policy_errors(loaded.policy, _specs(self._registry))
        if errors:
            raise ValueError("invalid policy: " + "; ".join(errors))
        return loaded

    async def usage(
        self,
        uow: UnitOfWork,
        policy: Policy,
        action: ActionName,
        agent_id: str,
        params: JsonObject,
        now: datetime,
        *,
        exclude: str | None = None,
    ) -> Mapping[str, Decimal]:
        """Накопленное для `evaluate`. Решение по нему действительно, только если записано
        в той же транзакции: иначе параллельные заявки пройдут обе.

        Лимит с `require_approval` ограничивает самостоятельность агента, поэтому одобренное
        человеком в него не входит; лимит с `deny` — общий потолок, входит всё.
        """
        used: dict[str, Decimal] = {}
        for rule, limit in policy.limits(action, agent_id):
            used[rule.id] = await uow.intents.spent(
                SpendingFilter(
                    action=action,
                    since=await self._since(uow, action.connector, now - limit.window),
                    now=now,
                    amount_field=limit.field,
                    agent_id=agent_id if limit.per_agent else None,
                    group={name: str(params.get(name)) for name in limit.group_by},
                    autonomous_only=rule.effect is Effect.REQUIRE_APPROVAL,
                    exclude=exclude,
                )
            )
        return used

    async def recheck(
        self, uow: UnitOfWork, intent: Intent, now: datetime, *, approving: bool = False
    ) -> Decision | None:
        """`blocking_decision` по активной политике; сама заявка в накопленное не входит."""
        policy = self.current
        usage = await self.usage(
            uow, policy, intent.action, intent.agent_id, intent.params, now, exclude=intent.id
        )
        human_approved = approving or intent.decided_by is not None
        return blocking_decision(policy, intent, human_approved=human_approved, usage=usage)

    async def pending_reset_at(self, uow: UnitOfWork) -> datetime | None:
        return await self._mark(uow, PENDING_RESET_KEY)

    async def _since(self, uow: UnitOfWork, connector: str, start: datetime) -> datetime:
        mark = await self._mark(uow, SPENDING_RESET_KEY + connector)
        return start if mark is None else max(start, mark)

    async def _mark(self, uow: UnitOfWork, key: str) -> datetime | None:
        mark = await uow.kv.get(key) if self._demo_mode else None
        return None if mark is None else datetime.fromisoformat(mark)
