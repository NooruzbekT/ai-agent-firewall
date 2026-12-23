from __future__ import annotations

from dataclasses import dataclass

import httpx2

from aff.agent.application.run_service import RunService
from aff.agent.application.tool_runtime import ToolRuntime
from aff.agent.bootstrap.settings import AgentSettings
from aff.agent.domain.ports import Clock, IdGenerator, LlmPort
from aff.agent.infrastructure.bypass_probe import HttpBypassProbe
from aff.agent.infrastructure.gateway_client import HttpGatewayClient
from aff.agent.infrastructure.llm_client import OpenAiCompatibleLlm
from aff.agent.infrastructure.memory_run_repository import MemoryRunRepository
from aff.agent.infrastructure.memory_token_vault import MemoryTokenVault
from aff.agent.infrastructure.system import SystemClock, UlidRunIds


@dataclass(slots=True)
class Overrides:
    gateway_transport: httpx2.AsyncBaseTransport | None = None
    probe_transport: httpx2.AsyncBaseTransport | None = None
    llm: LlmPort | None = None
    clock: Clock | None = None
    ids: IdGenerator | None = None


class Container:
    def __init__(self, settings: AgentSettings, overrides: Overrides | None = None) -> None:
        overrides = overrides or Overrides()
        self.settings = settings
        self.clock: Clock = overrides.clock or SystemClock()
        self.gateway = HttpGatewayClient(
            settings.gateway_base_url,
            settings.agent_api_key.get_secret_value(),
            timeout=settings.gateway_timeout_seconds,
            transport=overrides.gateway_transport,
        )
        self._llm_client: OpenAiCompatibleLlm | None = None
        llm: LlmPort | None = overrides.llm
        if llm is None and settings.llm_configured:
            self._llm_client = OpenAiCompatibleLlm(
                settings.llm_base_url,
                settings.llm_api_key.get_secret_value(),
                settings.llm_model,
                timeout=settings.llm_timeout_seconds,
            )
            llm = self._llm_client
        self.runs = RunService(
            runs=MemoryRunRepository(),
            runtime=self._new_runtime,
            llm=llm,
            probe=HttpBypassProbe(
                AgentSettings.split(settings.bypass_targets), transport=overrides.probe_transport
            ),
            clock=self.clock,
            ids=overrides.ids or UlidRunIds(),
            max_steps=settings.max_steps,
            approval_wait=settings.approval_wait_seconds,
            run_timeout=settings.run_timeout_seconds,
        )

    def _new_runtime(self, run_id: str) -> ToolRuntime:
        return ToolRuntime(
            gateway=self.gateway.for_session(run_id),
            vault=MemoryTokenVault(),
            poll_interval=self.settings.approval_poll_seconds,
        )

    async def aclose(self) -> None:
        await self.runs.aclose()
        await self.gateway.aclose()
        if self._llm_client is not None:
            await self._llm_client.aclose()
