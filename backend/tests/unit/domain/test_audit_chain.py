from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from aff.gateway.domain.entities.audit_event import (
    AuditAnchor,
    AuditEvent,
    AuditEventType,
    AuditRecord,
    ChainHead,
)
from aff.gateway.domain.services.audit_chain import GENESIS_HASH, AuditChain
from tests.fakes.system import FixedClock

CHAIN = AuditChain("audit-key")


def build_chain(clock: FixedClock, n: int = 4) -> list[AuditRecord]:
    records: list[AuditRecord] = []
    prev = GENESIS_HASH
    for seq in range(1, n + 1):
        event = AuditEvent(
            id=f"evt_{seq:06d}",
            ts=clock.advance(1),
            event=AuditEventType.AGENT_REQUEST,
            actor="agent:agent-demo",
            data={"tool": "preview_operation", "amount": "100.00", "risk": 42},
            intent_id="int_000001",
        )
        record = CHAIN.seal(seq, event, prev)
        records.append(record)
        prev = record.hash
    return records


def test_first_record_links_to_genesis(clock: FixedClock) -> None:
    first = build_chain(clock, 1)[0]
    assert first.prev_hash == "0" * 64
    assert first.hash == CHAIN.hash(1, first.event, GENESIS_HASH)


def test_valid_chain(clock: FixedClock) -> None:
    result = CHAIN.verify(build_chain(clock))
    assert (result.valid, result.checked, result.broken_at) == (True, 4, None)


def test_empty_chain_is_valid() -> None:
    assert CHAIN.verify([]).valid


def test_resumes_after_a_checkpoint(clock: FixedClock) -> None:
    records = build_chain(clock)
    first = CHAIN.verify(records[:2])
    assert first.head == ChainHead(2, records[1].hash, 2)

    rest = CHAIN.verify(records[2:], first.head)

    assert (rest.valid, rest.checked) == (True, 4)
    assert rest.head == ChainHead(4, records[3].hash, 4)
    assert CHAIN.verify([], rest.head) == rest


def test_resumed_check_still_links_to_the_checkpoint(clock: FixedClock) -> None:
    records = build_chain(clock)
    head = CHAIN.verify(records[:2]).head
    assert head is not None

    result = CHAIN.verify(records[2:], replace(head, hash="f" * 64))
    assert (result.valid, result.broken_at, result.head) == (False, 3, None)
    tampered = replace(records[3], event=replace(records[3].event, actor="admin"))
    result = CHAIN.verify([records[2], tampered], head)
    assert (result.valid, result.broken_at) == (False, 4)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda e: replace(e, data={"tool": "preview_operation", "amount": "900.00", "risk": 42}),
        lambda e: replace(e, data={"tool": "preview_operation ", "amount": "100.00", "risk": 42}),
        lambda e: replace(e, actor="admin"),
        lambda e: replace(e, event=AuditEventType.OPERATION_EXECUTED),
        lambda e: replace(e, ts=e.ts + timedelta(microseconds=1)),
        lambda e: replace(e, intent_id="int_000002"),
        lambda e: replace(
            e, data={"tool": "preview_operation", "amount": "100.00", "risk": 42, "n": 1}
        ),
    ],
    ids=["data", "whitespace", "actor", "event", "ts", "intent", "added-key"],
)
def test_tampered_record_detected(
    clock: FixedClock, tamper: Callable[[AuditEvent], AuditEvent]
) -> None:
    records = build_chain(clock)
    records[2] = replace(records[2], event=tamper(records[2].event))
    result = CHAIN.verify(records)
    assert (result.valid, result.broken_at) == (False, 3)


def test_deleted_record_detected(clock: FixedClock) -> None:
    records = build_chain(clock)
    del records[1]
    result = CHAIN.verify(records)
    assert (result.valid, result.broken_at) == (False, 3)


def test_rehashed_record_breaks_next_link(clock: FixedClock) -> None:
    records = build_chain(clock)
    forged = replace(records[1].event, actor="admin")
    records[1] = CHAIN.seal(2, forged, records[1].prev_hash)
    result = CHAIN.verify(records)
    assert (result.valid, result.broken_at) == (False, 3)


def test_naive_timestamp_rejected() -> None:
    event = AuditEvent(
        id="evt_1", ts=datetime(2026, 12, 20), event=AuditEventType.AUTH_FAILED, actor="anon"
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        CHAIN.seal(1, event, GENESIS_HASH)


def test_number_to_string_type_change_detected(clock: FixedClock) -> None:
    records = build_chain(clock)
    data = {"tool": "preview_operation", "amount": "100.00", "risk": "42"}
    records[1] = replace(records[1], event=replace(records[1].event, data=data))
    assert CHAIN.verify(records).broken_at == 2


def test_seq_type_change_detected(clock: FixedClock) -> None:
    records = build_chain(clock)
    records[0] = replace(records[0], seq="1")  # type: ignore[arg-type]
    result = CHAIN.verify(records)
    assert (result.valid, result.checked) == (False, 1)


def test_unhashable_stored_record_reported_not_raised(clock: FixedClock) -> None:
    records = build_chain(clock)
    naive = replace(records[2].event, ts=records[2].event.ts.replace(tzinfo=None))
    records[2] = replace(records[2], event=naive)
    result = CHAIN.verify(records)
    assert (result.valid, result.broken_at) == (False, 3)


def test_chain_rebuilt_without_the_key_is_rejected(clock: FixedClock) -> None:
    records = build_chain(clock)
    forger = AuditChain("guessed-key")
    prev = records[0].hash
    for i in range(1, len(records)):
        event = records[i].event if i != 1 else replace(records[i].event, actor="admin")
        records[i] = forger.seal(records[i].seq, event, prev)
        prev = records[i].hash
    assert CHAIN.verify(records).broken_at == 2


def test_empty_key_rejected() -> None:
    with pytest.raises(ValueError, match="empty"):
        AuditChain("")


class TestAnchor:
    def test_holds_for_the_anchored_record(self, clock: FixedClock) -> None:
        records = build_chain(clock)
        anchor = CHAIN.anchor(4, records[3].hash, clock.now())
        assert CHAIN.anchor_holds(anchor, records[3].hash)
        assert CHAIN.anchor_signed(anchor)

    def test_truncated_tail_detected(self, clock: FixedClock) -> None:
        records = build_chain(clock)
        anchor = CHAIN.anchor(4, records[3].hash, clock.now())
        assert not CHAIN.anchor_holds(anchor, None)

    def test_genesis_anchor_holds_against_the_genesis_hash(self, clock: FixedClock) -> None:
        anchor = CHAIN.genesis_anchor(clock.now())
        assert (anchor.seq, anchor.hash) == (0, GENESIS_HASH)
        assert CHAIN.anchor_holds(anchor, GENESIS_HASH)

    def test_other_hash_at_anchored_seq_detected(self, clock: FixedClock) -> None:
        records = build_chain(clock)
        anchor = CHAIN.anchor(4, records[3].hash, clock.now())
        assert not CHAIN.anchor_holds(anchor, "f" * 64)

    @pytest.mark.parametrize(
        "forge",
        [
            lambda a: replace(a, seq=a.seq - 1),
            lambda a: replace(a, hash="f" * 64),
            lambda a: replace(a, at=a.at - timedelta(seconds=1)),
            lambda a: replace(a, mac=AuditChain("other").anchor(a.seq, a.hash, a.at).mac),
            lambda a: replace(a, mac=""),
        ],
        ids=["seq", "hash", "at", "foreign-key", "empty-mac"],
    )
    def test_forged_anchor_rejected(
        self, clock: FixedClock, forge: Callable[[AuditAnchor], AuditAnchor]
    ) -> None:
        records = build_chain(clock)
        anchor = forge(CHAIN.anchor(4, records[3].hash, clock.now()))
        assert not CHAIN.anchor_signed(anchor)
        assert not CHAIN.anchor_holds(anchor, records[3].hash)
