from __future__ import annotations

import asyncio
import importlib.util
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType

import pytest

PROXY = Path(__file__).parents[4] / "scripts" / "egress_proxy.py"


def _proxy() -> ModuleType:
    spec = importlib.util.spec_from_file_location("egress_proxy_script", PROXY)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


egress = _proxy()
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/"


@pytest.mark.parametrize(
    ("url", "host"),
    [
        (GEMINI, "generativelanguage.googleapis.com"),
        ("https://API.Groq.com:443/openai/v1", "api.groq.com"),
        ("", "api.groq.com"),
    ],
    ids=["gemini", "case-and-port", "agent-default"],
)
def test_policy_allows_only_the_llm_host(url: str, host: str) -> None:
    assert egress.Policy.from_llm_url(url) == egress.Policy(host)


@pytest.mark.parametrize(
    "url", ["http://api.groq.com/openai/v1", "https://llm.local:8443/v1", "api.groq.com"]
)
def test_policy_rejects_urls_the_proxy_cannot_pass(url: str) -> None:
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        egress.Policy.from_llm_url(url)


@pytest.mark.parametrize(
    ("head", "allowed"),
    [
        (b"CONNECT api.groq.com:443 HTTP/1.1\r\nHost: api.groq.com:443\r\n\r\n", True),
        (b"CONNECT API.GROQ.COM:443 HTTP/1.1\r\n\r\n", True),
        (b"CONNECT evil.test:443 HTTP/1.1\r\n\r\n", False),
        (b"CONNECT api.groq.com:80 HTTP/1.1\r\n\r\n", False),
        (b"CONNECT api.groq.com.evil.test:443 HTTP/1.1\r\n\r\n", False),
        (b"CONNECT host.docker.internal:8080 HTTP/1.1\r\n\r\n", False),
        (b"GET http://api.groq.com/ HTTP/1.1\r\n\r\n", False),
        (b"CONNECT api.groq.com:443\r\n\r\n", False),
    ],
    ids=["ok", "case", "other-host", "other-port", "suffix", "host", "plain-http", "no-version"],
)
def test_only_connect_to_the_llm_host_and_port(head: bytes, allowed: bool) -> None:
    target = egress.Policy("api.groq.com").target(head)
    assert (target == ("api.groq.com", 443)) is allowed


@pytest.fixture
async def echo() -> AsyncIterator[int]:
    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(await reader.read(100))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1]


async def _through_proxy(policy: object, request: bytes) -> bytes:
    proxy = await egress.start(policy, "127.0.0.1", 0)
    async with proxy:
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", proxy.sockets[0].getsockname()[1]
        )
        writer.write(request)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return data


async def test_tunnel_carries_bytes_to_the_allowed_host(echo: int) -> None:
    policy = egress.Policy("127.0.0.1", echo)
    data = await _through_proxy(policy, f"CONNECT 127.0.0.1:{echo} HTTP/1.1\r\n\r\nping".encode())
    assert data == egress.ESTABLISHED + b"ping"


async def test_other_destination_gets_403_and_no_connection(echo: int) -> None:
    policy = egress.Policy("api.groq.com")
    data = await _through_proxy(policy, f"CONNECT 127.0.0.1:{echo} HTTP/1.1\r\n\r\nping".encode())
    assert data == egress.FORBIDDEN
