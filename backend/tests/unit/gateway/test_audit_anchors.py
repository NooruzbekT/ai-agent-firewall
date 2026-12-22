from __future__ import annotations

from pathlib import Path

from aff.gateway.infrastructure.audit_anchors import FileAuditAnchorStore
from tests.fakes.system import DEFAULT_NOW
from tests.fakes.uow import TEST_AUDIT_CHAIN


async def test_missing_file_means_no_anchor(tmp_path: Path) -> None:
    assert await FileAuditAnchorStore(tmp_path / "anchors.log").latest() is None


async def test_round_trip_keeps_the_signature_valid(tmp_path: Path) -> None:
    store = FileAuditAnchorStore(tmp_path / "nested" / "anchors.log")
    first = TEST_AUDIT_CHAIN.anchor(1, "a" * 64, DEFAULT_NOW)
    second = TEST_AUDIT_CHAIN.anchor(2, "b" * 64, DEFAULT_NOW)
    await store.append(first)
    await store.append(second)

    latest = await store.latest()

    assert latest == second
    assert latest is not None
    assert TEST_AUDIT_CHAIN.anchor_holds(latest, "b" * 64)


async def test_corrupt_last_line_fails_the_check(tmp_path: Path) -> None:
    path = tmp_path / "anchors.log"
    store = FileAuditAnchorStore(path)
    await store.append(TEST_AUDIT_CHAIN.anchor(1, "a" * 64, DEFAULT_NOW))
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{not json\n")

    latest = await store.latest()

    assert latest is not None
    assert not TEST_AUDIT_CHAIN.anchor_holds(latest, "a" * 64)


async def test_torn_last_line_is_skipped(tmp_path: Path) -> None:
    """Сбой посреди записи оставляет строку без перевода строки: это не порча."""
    path = tmp_path / "anchors.log"
    store = FileAuditAnchorStore(path)
    first = TEST_AUDIT_CHAIN.anchor(1, "a" * 64, DEFAULT_NOW)
    await store.append(first)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 2, "ha')

    assert await store.latest() == first


async def test_append_after_a_torn_line_starts_a_new_line(tmp_path: Path) -> None:
    path = tmp_path / "anchors.log"
    store = FileAuditAnchorStore(path)
    await store.append(TEST_AUDIT_CHAIN.anchor(1, "a" * 64, DEFAULT_NOW))
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 2, "ha')
    second = TEST_AUDIT_CHAIN.anchor(2, "b" * 64, DEFAULT_NOW)

    await store.append(second)

    assert await store.latest() == second
    assert path.read_text(encoding="utf-8").endswith("\n")


async def test_empty_file_means_no_anchor(tmp_path: Path) -> None:
    path = tmp_path / "anchors.log"
    path.write_text("", encoding="utf-8")
    assert await FileAuditAnchorStore(path).latest() is None
