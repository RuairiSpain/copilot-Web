"""Persist explicitly enabled Graph user-credit results as local snapshots."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import InvalidOperation
from typing import Literal
from uuid import UUID, uuid5

from ..ledger import CollectionAttempt, Snapshot, SnapshotLedger
from ..normalization import normalize_m365_credit
from ._checkpoint import (
    decode_decimal_rows,
    encode_decimal_rows,
    encode_envelope,
    store_outcome,
    validate_attempt_id,
)
from .m365 import GraphResult, _request, _select_user_credit, fetch_user_credits

PARTITION_NAMESPACE = UUID("f653266d-823a-40c6-87cf-2d21bc794b03")
MAX_ROWS = 100_000
DECIMAL_FIELDS = frozenset({"consumedQuantity", "sessionCount"})


@dataclass(frozen=True)
class M365UserFeedResult:
    tenant_id: str
    day: date
    status: Literal["complete", "denied", "incomplete", "failed"]
    rows: tuple[dict[str, object], ...]
    retry_after: float | None = None


def _validate_result(result: M365UserFeedResult) -> M365UserFeedResult:
    if result.status != "complete":
        raise ValueError("only complete M365 user-credit results can be recorded")
    try:
        tenant = str(UUID(result.tenant_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("tenant_id must be a UUID") from None
    if type(result.day) is not date or result.day >= datetime.now(UTC).date():
        raise ValueError("Graph reporting requires a completed UTC day")
    if len(result.rows) > MAX_ROWS:
        raise ValueError("M365 result exceeds row limit")
    rows = []
    for row in result.rows:
        selected = _select_user_credit(row)
        if selected != row:
            raise ValueError("M365 result contains unexpected fields")
        normalize_m365_credit(row=selected, tenant_id=tenant, reporting_day=result.day)
        rows.append(selected)
    return M365UserFeedResult(tenant, result.day, "complete", tuple(rows))


def _snapshot_for(validated: M365UserFeedResult, artifact_id: str, revision: int) -> Snapshot:
    try:
        artifact = str(UUID(artifact_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("artifact_id must be a UUID") from None
    start = datetime.combine(validated.day, time.min, tzinfo=UTC)
    return Snapshot(
        source="m365",
        partition_id=str(uuid5(PARTITION_NAMESPACE, validated.tenant_id)),
        start=start,
        end=start + timedelta(days=1),
        revision=revision,
        artifact_id=artifact,
        row_count=len(validated.rows),
    )


def record_m365_user_credits(
    ledger: SnapshotLedger, result: M365UserFeedResult, *, artifact_id: str, revision: int
) -> tuple[Snapshot, bool]:
    """Persist a caller-certified complete result; this is not an approval control."""
    validated = _validate_result(result)
    snapshot = _snapshot_for(validated, artifact_id, revision)
    return snapshot, ledger.record_inline(snapshot, _encode_result(validated))


def _encode_result(validated: M365UserFeedResult) -> bytes:
    return encode_envelope(
        {
            "schema": "m365-user-credit-snapshot/v1",
            "tenant_id": validated.tenant_id,
            "day": validated.day.isoformat(),
            "rows": encode_decimal_rows(validated.rows),
        }
    )


def collect_and_record_m365_user_credits(
    ledger: SnapshotLedger,
    *,
    tenant_id: str,
    day: date,
    token: str,
    artifact_id: str,
    revision: int,
    enabled: bool = False,
    approved_person_level: bool = False,
    request: Callable[[str, str], GraphResult] = _request,
) -> tuple[Snapshot, bool]:
    """Collect all Graph pages before recording; flags do not enforce authorization."""
    scope = _validate_result(M365UserFeedResult(tenant_id, day, "complete", ()))
    try:
        str(UUID(artifact_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("artifact_id must be a UUID") from None
    if type(revision) is not int or not 1 <= revision <= 2**63 - 1:
        raise ValueError("revision must be a positive signed 64-bit integer")
    if type(enabled) is not bool or type(approved_person_level) is not bool:
        raise ValueError("collection selections must be boolean")
    rows = fetch_user_credits(
        enabled=enabled,
        approved_person_level=approved_person_level,
        day=scope.day,
        token=token,
        request=request,
    )
    result = M365UserFeedResult(scope.tenant_id, scope.day, "complete", tuple(rows))
    return record_m365_user_credits(ledger, result, artifact_id=artifact_id, revision=revision)


def _decode_result(payload: bytes) -> M365UserFeedResult:
    try:
        envelope = json.loads(payload)
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"schema", "tenant_id", "day", "rows"}
            or envelope["schema"] != "m365-user-credit-snapshot/v1"
            or not isinstance(envelope["rows"], list)
            or len(envelope["rows"]) > MAX_ROWS
        ):
            raise ValueError("invalid M365 snapshot envelope")
        day = date.fromisoformat(envelope["day"])
        rows = decode_decimal_rows(envelope["rows"], DECIMAL_FIELDS)
        result = M365UserFeedResult(envelope["tenant_id"], day, "complete", tuple(rows))
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError, KeyError, InvalidOperation):
        raise ValueError("invalid M365 snapshot envelope") from None
    return _validate_result(result)


def read_m365_user_credits(ledger: SnapshotLedger, artifact_id: str) -> M365UserFeedResult:
    """Read and revalidate a local user-credit snapshot without float conversion."""
    validated = _decode_result(ledger.read_inline(artifact_id))
    snapshot = ledger.get(artifact_id)
    if snapshot != _snapshot_for(validated, artifact_id, snapshot.revision):
        raise ValueError("M365 snapshot metadata does not match artifact")
    return validated


def record_m365_outcome(
    ledger: SnapshotLedger,
    result: M365UserFeedResult,
    *,
    attempt_id: str,
    artifact_id: str | None = None,
    revision: int = 1,
) -> tuple[CollectionAttempt, bool]:
    """Persist an outcome and any complete snapshot atomically, not as authorization."""
    attempt = validate_attempt_id(attempt_id)
    if result.status not in ("complete", "denied", "incomplete", "failed"):
        raise ValueError("unsupported collection status")
    if result.status == "complete":
        if artifact_id is None:
            raise ValueError("complete outcomes require an artifact")
        validated = _validate_result(result)
        snapshot = _snapshot_for(validated, artifact_id, revision)
        payload = _encode_result(validated)
    else:
        if result.rows or artifact_id is not None:
            raise ValueError("noncomplete outcomes cannot contain rows or an artifact")
        validated = _validate_result(
            M365UserFeedResult(result.tenant_id, result.day, "complete", ())
        )
        snapshot = _snapshot_for(validated, attempt, 1)
        payload = None
    return store_outcome(
        ledger, snapshot, attempt_id=attempt, status=result.status, payload=payload
    )
