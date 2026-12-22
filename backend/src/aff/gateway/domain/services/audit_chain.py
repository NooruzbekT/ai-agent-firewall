from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from aff.gateway.domain.entities.audit_event import (
    AuditEvent,
    AuditRecord,
    ChainHead,
    ChainVerification,
)
from aff.shared.crypto import canonical_json, constant_time_equals, sha256_hex

GENESIS_HASH = "0" * 64


def _iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("audit timestamps must be timezone-aware")
    return ts.astimezone(UTC).isoformat(timespec="microseconds")


def record_payload(seq: int, event: AuditEvent, prev_hash: str) -> dict[str, object]:
    return {
        "seq": seq,
        "id": event.id,
        "ts": _iso(event.ts),
        "event": str(event.event),
        "actor": event.actor,
        "agent_id": event.agent_id,
        "intent_id": event.intent_id,
        "operation_id": event.operation_id,
        "request_id": event.request_id,
        "data": event.data,
        "prev_hash": prev_hash,
    }


def chain_hash(seq: int, event: AuditEvent, prev_hash: str) -> str:
    # В отличие от хеша params, правка пробелов и JSON-типов должна ломать цепочку.
    payload = canonical_json(
        record_payload(seq, event, prev_hash), strip_strings=False, numbers_as_strings=False
    )
    return sha256_hex(prev_hash + payload)


def seal(seq: int, event: AuditEvent, prev_hash: str) -> AuditRecord:
    return AuditRecord(seq, event, prev_hash, chain_hash(seq, event, prev_hash))


def verify_chain(
    records: Iterable[AuditRecord], after: ChainHead | None = None
) -> ChainVerification:
    """Записи идут по `seq`, начиная сразу после `after`, если он задан.

    `broken_at` — seq первой битой записи; `checked` включает `after.checked`.
    """
    head = after
    expected_prev = after.hash if after else GENESIS_HASH
    checked = after.checked if after else 0
    for record in records:
        checked += 1
        try:
            expected_hash = chain_hash(record.seq, record.event, record.prev_hash)
        except (ValueError, TypeError):
            return ChainVerification(valid=False, checked=checked, broken_at=record.seq)
        link_ok = constant_time_equals(record.prev_hash, expected_prev)
        hash_ok = constant_time_equals(record.hash, expected_hash)
        if not (link_ok and hash_ok):
            return ChainVerification(valid=False, checked=checked, broken_at=record.seq)
        expected_prev = record.hash
        head = ChainHead(record.seq, record.hash, checked)
    return ChainVerification(valid=True, checked=checked, head=head)
