from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from aff.gateway.domain.entities.audit_event import AuditAnchor
from aff.gateway.infrastructure.audit_anchors import FileAuditAnchorStore
from tests.integration.conftest import TRANSFER, Gateway


def anchors_file(gateway: Gateway) -> Path:
    return gateway.container.settings.audit_anchor_path


async def activity(gateway: Gateway, n: int = 2) -> None:
    for _ in range(n):
        assert (await gateway.preview("bank.transfer", TRANSFER)).status_code == 200


async def verify(gateway: Gateway) -> dict[str, object]:
    response = await gateway.operator.get("/admin/audit/verify")
    assert response.status_code == 200
    body: dict[str, object] = response.json()
    return body


async def test_startup_writes_a_genesis_anchor(gateway: Gateway) -> None:
    latest = await FileAuditAnchorStore(anchors_file(gateway)).latest()
    assert latest is not None
    assert latest.seq == 0
    await activity(gateway)
    assert (await verify(gateway))["valid"] is True


@pytest.mark.parametrize(
    "tamper",
    [
        lambda path: path.unlink(),
        lambda path: path.write_text("", encoding="utf-8"),
        lambda path: path.write_text('{"seq": 1}\n', encoding="utf-8"),
    ],
    ids=["deleted", "emptied", "garbage"],
)
async def test_tampered_anchor_file_is_reported(
    gateway: Gateway, tamper: Callable[[Path], object]
) -> None:
    await activity(gateway)
    await gateway.container.audit_integrity.anchor()
    tamper(anchors_file(gateway))

    result = await verify(gateway)

    assert (result["valid"], result["broken_at"], result["anchor_mismatch"]) == (False, None, True)
    summary = (await gateway.operator.get("/admin/summary")).json()
    assert summary["audit_valid"] is False


async def test_anchor_written_during_verification_is_not_a_mismatch(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Реальная SQLite: якорь на запись, закоммиченную во время проверки, не ложная тревога."""
    integrity = gateway.container.audit_integrity
    await activity(gateway)
    await integrity.anchor()
    store = FileAuditAnchorStore(anchors_file(gateway))
    read_latest = store.latest

    async def latest_then_new_anchor() -> AuditAnchor | None:
        anchor = await read_latest()
        monkeypatch.setattr(store, "latest", read_latest)
        await activity(gateway, 1)
        await integrity.anchor()
        return anchor

    monkeypatch.setattr(store, "latest", latest_then_new_anchor)
    monkeypatch.setattr(integrity, "_anchors", store)

    result = await verify(gateway)

    assert (result["valid"], result["anchor_mismatch"]) == (True, False)
    latest = await read_latest()
    assert latest is not None
    assert latest.seq == len(await gateway.audit())
