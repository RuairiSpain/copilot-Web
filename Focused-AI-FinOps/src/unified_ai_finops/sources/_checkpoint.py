"""Bounded JSON encoding for local source snapshots."""

import json
from decimal import Decimal
from typing import Literal
from uuid import UUID

from ..ledger import MAX_INLINE_ARTIFACT_BYTES, CollectionAttempt, Snapshot, SnapshotLedger


def validate_attempt_id(value: str) -> str:
    try:
        attempt = UUID(value)
        if attempt.int == 0:
            raise ValueError("nil attempt ID")
        return str(attempt)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("attempt_id must be a non-nil UUID") from None


def store_outcome(
    ledger: SnapshotLedger,
    snapshot: Snapshot,
    *,
    attempt_id: str,
    status: Literal["complete", "denied", "incomplete", "failed"],
    payload: bytes | None,
) -> tuple[CollectionAttempt, bool]:
    attempt = CollectionAttempt(
        validate_attempt_id(attempt_id),
        snapshot.source,
        snapshot.partition_id,
        snapshot.start,
        snapshot.end,
        status,
        snapshot.artifact_id if status == "complete" else None,
    )
    if status == "complete":
        if payload is None:
            raise ValueError("complete outcomes require an artifact")
        _, created = ledger.record_inline_with_attempt(snapshot, payload, attempt)
    else:
        if payload is not None:
            raise ValueError("noncomplete outcomes cannot contain an artifact")
        created = ledger.record_attempt(attempt)
    return attempt, created


def encode_envelope(envelope: object) -> bytes:
    encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False)
    payload = bytearray()
    for chunk in encoder.iterencode(envelope):
        data = chunk.encode("utf-8")
        if len(payload) + len(data) > MAX_INLINE_ARTIFACT_BYTES:
            raise ValueError("artifact payload exceeds size limit")
        payload.extend(data)
    return bytes(payload)


def encode_decimal_rows(rows: tuple[dict[str, object], ...]) -> list[dict[str, object]]:
    return [
        {
            key: {"decimal": str(value)} if type(value) is Decimal else value
            for key, value in row.items()
        }
        for row in rows
    ]


def decode_decimal_rows(
    rows: list[object], decimal_fields: frozenset[str]
) -> list[dict[str, object]]:
    decoded = []
    for encoded_row in rows:
        if not isinstance(encoded_row, dict):
            raise TypeError("invalid snapshot row")
        row = {}
        for key, value in encoded_row.items():
            if isinstance(value, dict):
                if (
                    key not in decimal_fields
                    or set(value) != {"decimal"}
                    or not isinstance(value["decimal"], str)
                ):
                    raise ValueError("invalid snapshot decimal")
                value = Decimal(value["decimal"])
                if not value.is_finite():
                    raise ValueError("invalid snapshot decimal")
            row[key] = value
        decoded.append(row)
    return decoded
