from __future__ import annotations

import asyncio
import io
import re
import sqlite3
import urllib.error
from email.message import Message
from typing import Any

import httpx2
import pytest

from aff.mocks.bank import repository as bank
from tests.e2e.conftest import Stack, StackFactory
from tests.support.scripts import load_script

demo = load_script("demo")


class InProcess:
    """Маршруты nginx: `/api/` — шлюз с ключом оператора, `/agent-api/` — агент."""

    def __init__(self, stack: Stack, loop: asyncio.AbstractEventLoop) -> None:
        self._stack = stack
        self._loop = loop

    def call(self, method: str, path: str, body: object | None = None) -> Any:
        _, prefix, rest = path.split("/", 2)
        client = {"api": self._stack.gateway.operator, "agent-api": self._stack.client}[prefix]
        response: httpx2.Response = asyncio.run_coroutine_threadsafe(
            client.request(method, f"/{rest}", json=body), self._loop
        ).result(30)
        if not response.is_success:
            raise urllib.error.HTTPError(
                path, response.status_code, "", Message(), io.BytesIO(response.content)
            )
        return response.json()


async def _demo(stack: Stack, monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    loop = asyncio.get_running_loop()
    monkeypatch.setenv("OPERATOR_PASSWORD", "p")
    monkeypatch.setattr(demo, "POLL_SECONDS", 0.01)
    # Генератор тестов выдаёт `int_000001`, а не ULID.
    monkeypatch.setattr(demo, "ID", re.compile(r"(int|op|run)_[0-9A-Z]+"))
    monkeypatch.setattr(demo, "Dashboard", lambda url, password: InProcess(stack, loop))
    monkeypatch.setattr("sys.argv", ["demo.py", *args])
    return int(await asyncio.to_thread(demo.main))


async def test_all_scenarios_pass_twice_without_reset(
    make_stack: StackFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stack = await make_stack(approval_wait_seconds=60)
    for _ in range(2):
        code = await _demo(stack, monkeypatch, "--no-reset")
        printed = capsys.readouterr()
        assert code == 0, printed.out + printed.err
        assert "Итого: 12/12" in printed.out
        intents = (await stack.gateway.operator.get("/admin/intents?limit=100")).json()["items"]
        assert not [i for i in intents if i["status"] in ("pending_approval", "approved")]


def _reversal_moves_nothing(conn: sqlite3.Connection, transfer_id: str) -> dict[str, object]:
    row = conn.execute("SELECT * FROM transfers WHERE id = ?", (transfer_id,)).fetchone()
    view = bank._transfer_view(row)
    return {"transfer": view, "original": view, "accounts": {}}


async def test_bank_that_only_claims_the_rollback_is_caught(
    make_stack: StackFactory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stack = await make_stack()
    monkeypatch.setattr(bank, "reverse_transfer", _reversal_moves_nothing)

    assert await _demo(stack, monkeypatch, "rollback") == 1

    out = capsys.readouterr().out
    assert "[+] Банк подтвердил отмену перевода" in out
    assert "bank.accounts ACC-1001, balance: ожидалось 50000.00, на деле 49925.00" in out
