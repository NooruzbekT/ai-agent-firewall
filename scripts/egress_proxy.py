"""Выход агента в интернет в Compose: только туннель CONNECT к хосту из LLM_BASE_URL.

Агент сидит во внутренней сети без маршрута наружу, и этот прокси — его единственная дорога:
ни хост с опубликованным портом дашборда, ни произвольный адрес в интернете ему недоступны.
Запуск: `python egress_proxy.py` (порт 3128).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
from dataclasses import dataclass
from urllib.parse import urlsplit

from aff.agent.bootstrap.settings import AgentSettings

PORT = 3128
HTTPS_PORT = 443
HEAD_LIMIT = 8192
HEAD_TIMEOUT_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 10.0
# С запасом над LLM_TIMEOUT_SECONDS (60 по умолчанию): молчание модели при генерации — не обрыв.
IDLE_TIMEOUT_SECONDS = 300.0
CHUNK = 65536

FORBIDDEN = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
ESTABLISHED = b"HTTP/1.1 200 Connection Established\r\n\r\n"

log = logging.getLogger("egress")


@dataclass(frozen=True, slots=True)
class Policy:
    host: str
    port: int = HTTPS_PORT

    @classmethod
    def from_llm_url(cls, raw: str) -> Policy:
        url = raw.strip() or str(AgentSettings.model_fields["llm_base_url"].default)
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("LLM_BASE_URL must be an https URL to pass the egress proxy")
        if parts.port not in (None, HTTPS_PORT):
            raise ValueError("LLM_BASE_URL: the egress proxy passes port 443 only")
        return cls(parts.hostname.lower())

    def target(self, head: bytes) -> tuple[str, int] | None:
        """Куда открыть туннель по `CONNECT host:port HTTP/1.x`; None — не пускать."""
        parts = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        if len(parts) != 3 or parts[0] != "CONNECT" or not parts[2].startswith("HTTP/1."):
            return None
        host, sep, port = parts[1].rpartition(":")
        if not sep or host.lower() != self.host or port != str(self.port):
            return None
        return self.host, self.port


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await asyncio.wait_for(reader.read(CHUNK), IDLE_TIMEOUT_SECONDS):
            writer.write(data)
            await writer.drain()
    except (OSError, TimeoutError):
        pass
    finally:
        writer.close()


async def _refuse(writer: asyncio.StreamWriter, answer: bytes) -> None:
    with contextlib.suppress(OSError):
        writer.write(answer)
        await writer.drain()
    writer.close()


async def handle(
    policy: Policy, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT_SECONDS)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, TimeoutError):
        writer.close()
        return
    destination = policy.target(head)
    if destination is None:
        # Только метод и цель: заголовки запроса агента в журнал не попадают.
        request = head.split(b"\r\n", 1)[0].split(b" ")[:2]
        log.warning("denied %s", b" ".join(request)[:200].decode("latin-1"))
        await _refuse(writer, FORBIDDEN)
        return
    try:
        upstream_reader, upstream_writer = await asyncio.wait_for(
            asyncio.open_connection(*destination), CONNECT_TIMEOUT_SECONDS
        )
    except (OSError, TimeoutError):
        log.warning("upstream %s:%s unreachable", *destination)
        await _refuse(writer, BAD_GATEWAY)
        return
    writer.write(ESTABLISHED)
    await writer.drain()
    await asyncio.gather(_pipe(reader, upstream_writer), _pipe(upstream_reader, writer))


async def start(policy: Policy, host: str, port: int) -> asyncio.Server:
    return await asyncio.start_server(
        lambda reader, writer: handle(policy, reader, writer), host, port, limit=HEAD_LIMIT
    )


async def _serve(policy: Policy) -> None:
    server = await start(policy, "0.0.0.0", PORT)  # noqa: S104 — слушает внутри контейнера
    async with server:
        await server.serve_forever()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        policy = Policy.from_llm_url(os.environ.get("LLM_BASE_URL", ""))
    except ValueError as exc:
        print(f"egress: {exc}", file=sys.stderr)
        return 1
    log.info("CONNECT allowed only to %s:%s", policy.host, policy.port)
    asyncio.run(_serve(policy))
    return 0


if __name__ == "__main__":
    sys.exit(main())
