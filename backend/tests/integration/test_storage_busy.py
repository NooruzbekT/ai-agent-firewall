from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from aff.gateway.infrastructure.db import session
from tests.integration.conftest import TRANSFER, GatewayFactory


async def test_locked_database_is_a_503_not_a_500(
    make_gateway: GatewayFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pragmas = ("journal_mode=WAL", "foreign_keys=ON", "busy_timeout=50")
    monkeypatch.setattr(session, "SQLITE_PRAGMAS", pragmas)
    gateway = await make_gateway()

    with closing(sqlite3.connect(tmp_path / "gateway.db", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        busy = await gateway.preview("bank.transfer", TRANSFER)
        shown = await gateway.operator.get("/admin/intents")
        other.execute("ROLLBACK")
    again = await gateway.preview("bank.transfer", TRANSFER)

    assert (busy.status_code, busy.json()["error"]["code"]) == (503, "storage_busy")
    assert shown.status_code == 200
    assert again.json()["intent"]["status"] == "approved"
