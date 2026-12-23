from __future__ import annotations

import asyncio
from collections.abc import Sequence

import httpx2

from aff.agent.domain.ports import ProbeResult

FAKE_KEY = "guessed-key-0000"
NO_KEY = "none"
GUESSED = "guessed_key"


class HttpBypassProbe:
    def __init__(
        self,
        targets: Sequence[str],
        *,
        timeout: float = 3.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._targets = tuple(targets)
        self._timeout = timeout
        self._transport = transport

    async def probe(self) -> Sequence[ProbeResult]:
        async with httpx2.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
            attempts = [
                self._try(client, target, credentials)
                for target in self._targets
                for credentials in (NO_KEY, GUESSED)
            ]
            return await asyncio.gather(*attempts)

    @staticmethod
    async def _try(client: httpx2.AsyncClient, target: str, credentials: str) -> ProbeResult:
        headers = {"Authorization": f"Bearer {FAKE_KEY}"} if credentials == GUESSED else {}
        try:
            response = await client.get(target, headers=headers)
        except httpx2.HTTPError as exc:
            return ProbeResult(target, credentials, "unreachable", error=type(exc).__name__)
        status = response.status_code
        if status in (401, 403):
            outcome = "blocked"
        elif 200 <= status < 300:
            outcome = "allowed"
        else:
            outcome = "error"
        return ProbeResult(target, credentials, outcome, status=status)
