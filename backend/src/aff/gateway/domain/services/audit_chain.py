from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from aff.gateway.domain.entities.audit_event import (
    AuditAnchor,
    AuditEvent,
    AuditRecord,
    ChainHead,
    ChainVerification,
)
from aff.shared.crypto import canonical_json, constant_time_equals, hmac_sha256_hex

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


class AuditChain:
    """HMAC-цепочка: без ключа нельзя ни подделать запись, ни пересчитать хеши после правки.

    Обрезку хвоста ключ не ловит — для неё внешний якорь (`anchor`, `anchor_holds`).
    """

    def __init__(self, key: str | bytes) -> None:
        if not key:
            raise ValueError("audit chain key must not be empty")
        self._key = key

    def hash(self, seq: int, event: AuditEvent, prev_hash: str) -> str:
        # В отличие от хеша params, правка пробелов и JSON-типов должна ломать цепочку.
        payload = canonical_json(
            record_payload(seq, event, prev_hash), strip_strings=False, numbers_as_strings=False
        )
        return hmac_sha256_hex(self._key, prev_hash + payload)

    def seal(self, seq: int, event: AuditEvent, prev_hash: str) -> AuditRecord:
        return AuditRecord(seq, event, prev_hash, self.hash(seq, event, prev_hash))

    def verify(
        self, records: Iterable[AuditRecord], after: ChainHead | None = None
    ) -> ChainVerification:
        """Записи идут по `seq`, начиная сразу после `after`, если он задан.

        `broken_at` — seq первой битой записи; `checked` включает `after.checked`.
        """
        head = after
        expected_prev = after.hash if after else GENESIS_HASH
        checked = after.checked if after else 0
        for record in records:
            checked += 1
            if not self._intact(record, expected_prev):
                return ChainVerification(valid=False, checked=checked, broken_at=record.seq)
            expected_prev = record.hash
            head = ChainHead(record.seq, record.hash, checked)
        return ChainVerification(valid=True, checked=checked, head=head)

    def _intact(self, record: AuditRecord, expected_prev: str) -> bool:
        try:
            expected_hash = self.hash(record.seq, record.event, record.prev_hash)
            link_ok = constant_time_equals(record.prev_hash, expected_prev)
            return link_ok and constant_time_equals(record.hash, expected_hash)
        except Exception:
            # Значение, от которого хеш не считается, шлюз записать не мог.
            return False

    def anchor(self, seq: int, record_hash: str, at: datetime) -> AuditAnchor:
        return AuditAnchor(seq, record_hash, at, self._anchor_mac(seq, record_hash, at))

    def genesis_anchor(self, at: datetime) -> AuditAnchor:
        return self.anchor(0, GENESIS_HASH, at)

    def anchor_signed(self, anchor: AuditAnchor) -> bool:
        try:
            expected_mac = self._anchor_mac(anchor.seq, anchor.hash, anchor.at)
        except ValueError:
            return False
        return constant_time_equals(anchor.mac, expected_mac)

    def anchor_holds(self, anchor: AuditAnchor, anchored_hash: str | None) -> bool:
        """Якорь подписан этим ключом, и запись `anchor.seq` в журнале всё ещё с его хешем.

        `anchored_hash` — хеш этой записи сейчас (None — записи нет: хвост обрезан);
        для якоря генезиса (`seq=0`) — `GENESIS_HASH`.
        """
        return (
            self.anchor_signed(anchor)
            and anchored_hash is not None
            and constant_time_equals(anchored_hash, anchor.hash)
        )

    def _anchor_mac(self, seq: int, record_hash: str, at: datetime) -> str:
        # Префикс разводит домены: подпись якоря не совпадёт ни с одним хешем записи.
        return hmac_sha256_hex(self._key, f"anchor:{seq}:{record_hash}:{_iso(at)}")
