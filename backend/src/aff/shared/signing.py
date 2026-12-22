from __future__ import annotations

from aff.shared.crypto import constant_time_equals, hmac_sha256_hex, sha256_hex

SIGNATURE_HEADER = "X-Gateway-Signature"
TIMESTAMP_HEADER = "X-Gateway-Timestamp"
NONCE_HEADER = "X-Gateway-Nonce"


def signing_string(
    service: str, method: str, path: str, timestamp: str, nonce: str, body: bytes
) -> str:
    """SERVICE\\nMETHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nSHA256(body).

    SERVICE привязывает подпись к одной цели: секрет у всех моков общий. PATH — сырой путь
    вместе с query, поэтому `?dry_run=true` нельзя подменить.
    """
    return f"{service}\n{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{sha256_hex(body)}"


def sign_request(
    secret: str, service: str, method: str, path: str, timestamp: str, nonce: str, body: bytes
) -> str:
    return hmac_sha256_hex(secret, signing_string(service, method, path, timestamp, nonce, body))


def verify_request_signature(
    secret: str,
    signature: str,
    service: str,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    body: bytes,
) -> bool:
    expected = sign_request(secret, service, method, path, timestamp, nonce, body)
    return constant_time_equals(expected, signature)
