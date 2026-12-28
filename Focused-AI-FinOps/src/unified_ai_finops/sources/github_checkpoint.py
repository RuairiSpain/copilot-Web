"""Persist complete GitHub billing feeds with lossless decimal values."""

import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import InvalidOperation
from uuid import UUID, uuid5

from ..ledger import CollectionAttempt, Snapshot, SnapshotLedger
from ._checkpoint import (
    decode_decimal_rows,
    encode_decimal_rows,
    encode_envelope,
    store_outcome,
    validate_attempt_id,
)
from .github import FIELDS, TOKEN_FIELDS, _select_item
from .github_config import GitHubFeed, GitHubFeedResult

PARTITION_NAMESPACE = UUID("b1ec4246-cba8-4ed1-8ae6-3d91a4b98419")
MAX_ROWS = 100_000
TEXT_FIELDS = frozenset({"product", "sku", "model", "unitType"})
DECIMAL_FIELDS = FIELDS - TEXT_FIELDS - TOKEN_FIELDS


def _validate_result(
    result: GitHubFeedResult, *, require_completed_window: bool = True
) -> GitHubFeedResult:
    if result.status != "complete":
        raise ValueError("only complete GitHub feed results can be recorded")
    if not isinstance(result.feed, GitHubFeed):
        raise TypeError("expected a GitHubFeed")
    feed = GitHubFeed.model_validate(
        {name: getattr(result.feed, name) for name in GitHubFeed.model_fields}
    )
    if (
        type(result.day) is not date
        or (require_completed_window and result.day >= datetime.now(UTC).date())
        or not feed.effective_from <= result.day < feed.effective_to
    ):
        raise ValueError("GitHub report day must be within the feed interval")
    if len(result.rows) > MAX_ROWS:
        raise ValueError("GitHub result exceeds row limit")
    center = str(feed.cost_center_id) if feed.cost_center_id else None
    validated = []
    for row in result.rows:
        selected = _select_item(row, report=feed.report, day=result.day, cost_center_id=center)
        if selected != row:
            raise ValueError("GitHub result contains unexpected or inconsistent fields")
        validated.append(selected)
    return GitHubFeedResult(feed, result.day, "complete", tuple(validated))


def _snapshot_for(validated: GitHubFeedResult, artifact_id: str, revision: int) -> Snapshot:
    feed = validated.feed
    try:
        artifact = str(UUID(artifact_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("artifact_id must be a UUID") from None
    partition = {
        "scope_kind": feed.scope_kind,
        "scope_name": feed.scope_name.casefold(),
        "report": feed.report,
        "cost_center_id": str(feed.cost_center_id) if feed.cost_center_id else None,
    }
    partition_name = json.dumps(partition, sort_keys=True, separators=(",", ":"))
    start = datetime.combine(validated.day, time.min, tzinfo=UTC)
    return Snapshot(
        source="github",
        partition_id=str(uuid5(PARTITION_NAMESPACE, partition_name)),
        start=start,
        end=start + timedelta(days=1),
        revision=revision,
        artifact_id=artifact,
        row_count=len(validated.rows),
    )


def record_github_feed(
    ledger: SnapshotLedger, result: GitHubFeedResult, *, artifact_id: str, revision: int
) -> tuple[Snapshot, bool]:
    """Commit a complete result locally; caller verifies source and authorization."""
    validated = _validate_result(result)
    snapshot = _snapshot_for(validated, artifact_id, revision)
    return snapshot, ledger.record_inline(snapshot, _encode_result(validated))


def _encode_result(validated: GitHubFeedResult) -> bytes:
    return encode_envelope(
        {
            "schema": "github-billing-snapshot/v1",
            "feed": validated.feed.model_dump(mode="json"),
            "day": validated.day.isoformat(),
            "rows": encode_decimal_rows(validated.rows),
        }
    )


def _decode_result(payload: bytes) -> GitHubFeedResult:
    try:
        envelope = json.loads(payload)
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"schema", "feed", "day", "rows"}
            or envelope["schema"] != "github-billing-snapshot/v1"
            or not isinstance(envelope["rows"], list)
            or len(envelope["rows"]) > MAX_ROWS
        ):
            raise ValueError("invalid GitHub snapshot envelope")
        feed = GitHubFeed.model_validate_json(json.dumps(envelope["feed"]))
        day = date.fromisoformat(envelope["day"])
        rows = decode_decimal_rows(envelope["rows"], DECIMAL_FIELDS)
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError, KeyError, InvalidOperation):
        raise ValueError("invalid GitHub snapshot envelope") from None
    return _validate_result(GitHubFeedResult(feed, day, "complete", tuple(rows)))


def read_github_feed(ledger: SnapshotLedger, artifact_id: str) -> GitHubFeedResult:
    """Read and revalidate a stored feed without converting decimals to floats."""
    result = _decode_result(ledger.read_inline(artifact_id))
    snapshot = ledger.get(artifact_id)
    if snapshot != _snapshot_for(result, artifact_id, snapshot.revision):
        raise ValueError("GitHub snapshot metadata does not match artifact")
    return result


def record_github_outcome(
    ledger: SnapshotLedger,
    result: GitHubFeedResult,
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
            GitHubFeedResult(result.feed, result.day, "complete", ()),
            require_completed_window=False,
        )
        snapshot = _snapshot_for(validated, attempt, 1)
        payload = None
    return store_outcome(
        ledger, snapshot, attempt_id=attempt, status=result.status, payload=payload
    )
