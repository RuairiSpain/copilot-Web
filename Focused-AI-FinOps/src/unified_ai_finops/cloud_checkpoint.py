"""Conditional cloud checkpoint for externally persisted, complete snapshots."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from .ledger import Snapshot, SnapshotLedger, Source
from .publication import (
    MAX_MANIFEST_BYTES,
    PublicationConflict,
    PublicationNotFound,
    PublicationOutcomeUnknown,
    Transport,
    _etag,
    _request,
    _token,
    _url,
)

_SCHEMA = "collection-checkpoint/v1"
_FIELDS = frozenset(
    {
        "schema",
        "generation",
        "source",
        "partition_id",
        "start",
        "end",
        "revision",
        "artifact_id",
        "row_count",
    }
)


@dataclass(frozen=True)
class CloudCheckpoint:
    snapshot: Snapshot
    generation: int


def _validated_snapshot(snapshot: Snapshot) -> Snapshot:
    if not isinstance(snapshot, Snapshot):
        raise TypeError("expected Snapshot")
    partition, artifact, start, end = SnapshotLedger._values(snapshot)
    if datetime.fromisoformat(end) > datetime.now(UTC):
        raise ValueError("snapshot end must not be in the future")
    if UUID(partition).int == 0 or UUID(artifact).int == 0:
        raise ValueError("partition and artifact IDs must not be nil")
    return Snapshot(
        source=snapshot.source,
        partition_id=partition,
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end),
        revision=snapshot.revision,
        artifact_id=artifact,
        row_count=snapshot.row_count,
    )


def _body(checkpoint: CloudCheckpoint) -> bytes:
    snapshot = checkpoint.snapshot
    return json.dumps(
        {
            "schema": _SCHEMA,
            "generation": checkpoint.generation,
            "source": snapshot.source,
            "partition_id": snapshot.partition_id,
            "start": snapshot.start.isoformat(),
            "end": snapshot.end.isoformat(),
            "revision": snapshot.revision,
            "artifact_id": snapshot.artifact_id,
            "row_count": snapshot.row_count,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def _parse(data: bytes) -> CloudCheckpoint:
    if not isinstance(data, bytes) or len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("invalid cloud checkpoint")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(value, dict) or set(value) != _FIELDS or value["schema"] != _SCHEMA:
            raise ValueError("invalid fields")
        generation = value["generation"]
        if type(generation) is not int or not 1 <= generation <= 2**63 - 1:
            raise ValueError("invalid generation")
        snapshot = _validated_snapshot(
            Snapshot(
                source=value["source"],
                partition_id=value["partition_id"],
                start=datetime.fromisoformat(value["start"]),
                end=datetime.fromisoformat(value["end"]),
                revision=value["revision"],
                artifact_id=value["artifact_id"],
                row_count=value["row_count"],
            )
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        UnicodeDecodeError,
        OverflowError,
        RecursionError,
    ):
        raise ValueError("invalid cloud checkpoint") from None
    return CloudCheckpoint(snapshot, generation)


def _checkpoint_url(account: str, container: str, source: Source, partition_id: str) -> str:
    if source not in ("foundry", "otel", "github", "m365"):
        raise ValueError("unsupported source")
    try:
        partition = UUID(partition_id)
        if partition.int == 0:
            raise ValueError("nil partition")
    except (ValueError, TypeError, AttributeError):
        raise ValueError("partition_id must be a non-nil UUID") from None
    root = _url(account, container).removesuffix("publication/manifest.json")
    return f"{root}checkpoints/{source}/{partition}.json"


def read_cloud_checkpoint(
    *,
    account: str,
    container: str,
    token: str,
    source: Source,
    partition_id: str,
    request: Transport = _request,
) -> tuple[CloudCheckpoint, str]:
    """Read one checkpoint or raise PublicationNotFound; storage is externally protected."""
    url = _checkpoint_url(account, container, source, partition_id)
    _token(token)
    response = request("GET", url, token, None, None)
    checkpoint = _parse(response.data)
    etag = _etag(response.etag)
    if checkpoint.snapshot.source != source or checkpoint.snapshot.partition_id != str(
        UUID(partition_id)
    ):
        raise ValueError("checkpoint belongs to a different partition")
    return checkpoint, etag


def _validate_transition(
    previous: CloudCheckpoint | None, snapshot: Snapshot, expected_initial_start: datetime | None
) -> bool:
    if previous is None:
        if expected_initial_start is None:
            raise PublicationNotFound("checkpoint is missing; explicit initialization required")
        if (
            not isinstance(expected_initial_start, datetime)
            or expected_initial_start.utcoffset() is None
            or expected_initial_start.astimezone(UTC) != snapshot.start
        ):
            raise ValueError("initial checkpoint start does not match the expected boundary")
        return False
    if previous.snapshot == snapshot:
        return True
    if previous.snapshot.start == snapshot.start and previous.snapshot.end == snapshot.end:
        raise ValueError("conflicting replay of checkpoint window")
    if previous.snapshot.end != snapshot.start:
        raise ValueError("checkpoint windows must be contiguous and advance")
    if previous.snapshot.artifact_id == snapshot.artifact_id:
        raise ValueError("successive windows must use different artifacts")
    if previous.generation == 2**63 - 1:
        raise ValueError("checkpoint generation limit reached")
    return False


def advance_cloud_checkpoint(
    *,
    account: str,
    container: str,
    token: str,
    snapshot: Snapshot,
    expected_initial_start: datetime | None = None,
    request: Transport = _request,
) -> tuple[CloudCheckpoint, str, bool]:
    """Conditionally advance one contiguous partition, or replay its latest snapshot.

    The caller must independently verify completeness, tenant authorization,
    immutable artifact persistence, source deduplication and initial start.
    A missing pointer is an error unless the caller explicitly supplies the
    expected initial boundary. Supplying it is not an authorization control.
    A write with an unknown outcome must be reconciled before progressing.
    Retrying the same snapshot recognizes it only while it is still the latest
    pointer; otherwise an external audit trail is required. This does not
    support corrections to prior windows, locking, scheduling, or atomic
    artifact-and-checkpoint writes.
    """
    current_snapshot = _validated_snapshot(snapshot)
    url = _checkpoint_url(
        account, container, current_snapshot.source, current_snapshot.partition_id
    )
    try:
        previous, previous_etag = read_cloud_checkpoint(
            account=account,
            container=container,
            token=token,
            source=current_snapshot.source,
            partition_id=current_snapshot.partition_id,
            request=request,
        )
    except PublicationNotFound:
        previous = None
        previous_etag = None
    replay = _validate_transition(previous, current_snapshot, expected_initial_start)
    if replay:
        if previous is None or previous_etag is None:
            raise RuntimeError("replay checkpoint is missing its ETag")
        return previous, previous_etag, False

    updated = CloudCheckpoint(current_snapshot, 1 if previous is None else previous.generation + 1)
    try:
        result = request("PUT", url, token, _body(updated), previous_etag)
    except PublicationConflict:
        current, etag = read_cloud_checkpoint(
            account=account,
            container=container,
            token=token,
            source=current_snapshot.source,
            partition_id=current_snapshot.partition_id,
            request=request,
        )
        if current.snapshot == current_snapshot:
            return current, etag, False
        raise
    try:
        new_etag = _etag(result.etag)
    except ValueError:
        raise PublicationOutcomeUnknown("checkpoint write requires reconciliation") from None
    return updated, new_etag, True
