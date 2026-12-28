"""Persist validated source snapshots before conditionally advancing checkpoints."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from .cloud_checkpoint import (
    CloudCheckpoint,
    _validate_transition,
    _validated_snapshot,
    advance_cloud_checkpoint,
    read_cloud_checkpoint,
)
from .ledger import MAX_INLINE_ARTIFACT_BYTES, Snapshot
from .publication import (
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationNotFound,
    PublicationOutcomeUnknown,
    Transport,
    _etag,
    _request,
    _token,
    _url,
)
from .sources import foundry_checkpoint, github_checkpoint, m365_checkpoint
from .sources._checkpoint import encode_envelope
from .sources.errors import SourceError
from .sources.foundry_scopes import ScopeResult
from .sources.github_config import GitHubFeedResult
from .sources.m365_checkpoint import M365UserFeedResult


@dataclass(frozen=True)
class CloudStore:
    account: str
    container: str


class CloudInitializationUncertain(PublicationError):
    """A prior initialization may have succeeded and needs independent recovery."""


class CloudEvidenceUncertain(PublicationError):
    """A checkpoint references missing or invalid evidence that needs recovery."""


class CloudCheckpointUncertain(PublicationError):
    """Stored checkpoint state is invalid and requires independent recovery."""


def _artifact_request(
    method: str, url: str, token: str, body: bytes | None, condition: str | None
) -> ManifestResponse:
    return _request(
        method,
        url,
        token,
        body,
        condition,
        response_limit=MAX_INLINE_ARTIFACT_BYTES,
        resource="source artifact",
    )


def _artifact_body(snapshot: Snapshot, source_payload: bytes) -> bytes:
    return encode_envelope(
        {
            "schema": "cloud-source-snapshot/v1",
            "snapshot": {
                "source": snapshot.source,
                "partition_id": snapshot.partition_id,
                "artifact_id": snapshot.artifact_id,
                "start": snapshot.start.isoformat(),
                "end": snapshot.end.isoformat(),
                "revision": snapshot.revision,
                "row_count": snapshot.row_count,
            },
            "source_payload": json.loads(source_payload),
        }
    )


def _artifact_url(evidence: CloudStore, snapshot: Snapshot) -> str:
    root = _url(evidence.account, evidence.container).removesuffix("publication/manifest.json")
    return f"{root}snapshots/{snapshot.source}/{snapshot.partition_id}/{snapshot.artifact_id}.json"


def read_cloud_source_snapshot(
    *,
    snapshot: Snapshot,
    evidence: CloudStore,
    evidence_token: str,
    artifact_request: Transport = _artifact_request,
) -> ScopeResult | GitHubFeedResult | M365UserFeedResult:
    """Revalidate a stored envelope; provenance and immutable storage are external."""
    snapshot = _validated_snapshot(snapshot)
    if snapshot.source not in ("foundry", "github", "m365"):
        raise ValueError("unsupported cloud source artifact")
    url = _artifact_url(evidence, snapshot)
    _token(evidence_token)
    response = artifact_request("GET", url, evidence_token, None, None)
    return _validate_cloud_source_response(snapshot, response)


def _validate_cloud_source_response(
    snapshot: Snapshot, response: ManifestResponse
) -> ScopeResult | GitHubFeedResult | M365UserFeedResult:
    _etag(response.etag)
    if not isinstance(response.data, bytes) or len(response.data) > MAX_INLINE_ARTIFACT_BYTES:
        raise ValueError("invalid cloud source artifact")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        envelope = json.loads(response.data, object_pairs_hook=unique_object)
        if not isinstance(envelope, dict) or set(envelope) != {
            "schema",
            "snapshot",
            "source_payload",
        }:
            raise ValueError("invalid fields")
        payload = encode_envelope(envelope["source_payload"])
        if _artifact_body(snapshot, payload) != response.data:
            raise ValueError("metadata differs")
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError):
        raise ValueError("invalid cloud source artifact") from None

    if snapshot.source == "foundry":
        result = foundry_checkpoint._decode_result(payload)
        actual = foundry_checkpoint._snapshot_for(result, snapshot.artifact_id, snapshot.revision)
    elif snapshot.source == "github":
        result = github_checkpoint._decode_result(payload)
        actual = github_checkpoint._snapshot_for(result, snapshot.artifact_id, snapshot.revision)
    elif snapshot.source == "m365":
        result = m365_checkpoint._decode_result(payload)
        actual = m365_checkpoint._snapshot_for(result, snapshot.artifact_id, snapshot.revision)
    else:
        raise ValueError("unsupported cloud source artifact")
    if _validated_snapshot(actual) != snapshot:
        raise ValueError("cloud source artifact does not match checkpoint")
    return result


def _validate_initialization_marker(data: bytes, snapshot: Snapshot) -> None:
    try:
        if not isinstance(data, bytes) or len(data) > 4096:
            raise ValueError("invalid marker size")
        value = json.loads(data)
        if not isinstance(value, dict) or set(value) != {
            "schema",
            "source",
            "partition_id",
            "initial_start",
        }:
            raise ValueError("invalid marker fields")
        start = datetime.fromisoformat(value["initial_start"])
        if (
            start.utcoffset() is None
            or start > snapshot.start
            or value["schema"] != "cloud-partition-initialization/v1"
            or value["source"] != snapshot.source
            or value["partition_id"] != snapshot.partition_id
            or encode_envelope(value) != data
        ):
            raise ValueError("invalid marker")
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, RecursionError, OverflowError):
        raise CloudInitializationUncertain(
            "initialization marker is invalid; independent checkpoint recovery required"
        ) from None


def store_cloud_snapshot(
    *,
    result: ScopeResult | GitHubFeedResult | M365UserFeedResult,
    artifact_id: str,
    revision: int,
    evidence: CloudStore,
    evidence_token: str,
    checkpoints: CloudStore,
    checkpoint_token: str,
    expected_initial_start: datetime | None = None,
    artifact_request: Transport = _artifact_request,
    checkpoint_request: Transport = _request,
) -> tuple[CloudCheckpoint, str, bool]:
    """Persist one complete source envelope before updating its cloud pointer.

    Storage isolation, locked retention, caller authorization, source completeness
    and artifact immutability are external prerequisites. This is not a security
    or approval boundary; it does not coordinate collection or process late data.
    """
    if isinstance(result, ScopeResult):
        foundry = foundry_checkpoint._validate_result(result)
        snapshot = foundry_checkpoint._snapshot_for(foundry, artifact_id, revision)
        source_payload = foundry_checkpoint._encode_result(foundry)
    elif isinstance(result, GitHubFeedResult):
        github = github_checkpoint._validate_result(result)
        snapshot = github_checkpoint._snapshot_for(github, artifact_id, revision)
        source_payload = github_checkpoint._encode_result(github)
    elif isinstance(result, M365UserFeedResult):
        m365 = m365_checkpoint._validate_result(result)
        snapshot = m365_checkpoint._snapshot_for(m365, artifact_id, revision)
        source_payload = m365_checkpoint._encode_result(m365)
    else:
        raise TypeError("unsupported source result")

    snapshot = _validated_snapshot(snapshot)
    if expected_initial_start is not None and (
        not isinstance(expected_initial_start, datetime)
        or expected_initial_start.utcoffset() is None
        or expected_initial_start.astimezone(UTC) != snapshot.start
    ):
        raise ValueError("initial checkpoint start does not match the snapshot boundary")
    evidence_root = _url(evidence.account, evidence.container).removesuffix(
        "publication/manifest.json"
    )
    checkpoint_root = _url(checkpoints.account, checkpoints.container).removesuffix(
        "publication/manifest.json"
    )
    if evidence_root == checkpoint_root:
        raise ValueError("evidence and checkpoints require different containers")
    _token(evidence_token)
    _token(checkpoint_token)
    data = _artifact_body(snapshot, source_payload)
    artifact_url = _artifact_url(evidence, snapshot)
    marker_url = f"{evidence_root}initializations/{snapshot.source}/{snapshot.partition_id}.json"
    try:
        previous, _ = read_cloud_checkpoint(
            account=checkpoints.account,
            container=checkpoints.container,
            token=checkpoint_token,
            source=snapshot.source,
            partition_id=snapshot.partition_id,
            request=checkpoint_request,
        )
    except PublicationNotFound:
        previous = None
    except ValueError:
        raise CloudCheckpointUncertain(
            "stored checkpoint is invalid; independent recovery required"
        ) from None
    replay = _validate_transition(previous, snapshot, expected_initial_start)
    try:
        marker_response = artifact_request("GET", marker_url, evidence_token, None, None)
    except PublicationNotFound:
        if previous is not None:
            raise CloudInitializationUncertain(
                "initialization marker missing; independent checkpoint recovery required"
            ) from None
    else:
        if previous is None:
            raise CloudInitializationUncertain(
                "initialization marker exists; independent checkpoint recovery required"
            )
        try:
            _etag(marker_response.etag)
        except ValueError:
            raise CloudInitializationUncertain(
                "initialization marker is invalid; independent checkpoint recovery required"
            ) from None
        _validate_initialization_marker(marker_response.data, previous.snapshot)
    if previous is not None and not replay:
        try:
            read_cloud_source_snapshot(
                snapshot=previous.snapshot,
                evidence=evidence,
                evidence_token=evidence_token,
                artifact_request=artifact_request,
            )
        except PublicationNotFound:
            raise CloudEvidenceUncertain(
                "checkpoint references missing source evidence; independent recovery required"
            ) from None
        except (ValueError, SourceError):
            raise CloudEvidenceUncertain(
                "checkpoint references invalid source evidence; independent recovery required"
            ) from None
    if replay:
        try:
            stored = artifact_request("GET", artifact_url, evidence_token, None, None)
        except PublicationNotFound:
            raise CloudEvidenceUncertain(
                "checkpoint references missing source evidence; independent recovery required"
            ) from None
        try:
            _validate_cloud_source_response(snapshot, stored)
        except (ValueError, SourceError):
            raise CloudEvidenceUncertain(
                "checkpoint references invalid source evidence; independent recovery required"
            ) from None
        if stored.data != data:
            raise PublicationConflict("source artifact conflicts with existing evidence") from None
    else:
        try:
            written = artifact_request("PUT", artifact_url, evidence_token, data, None)
            try:
                _etag(written.etag)
            except ValueError:
                raise PublicationOutcomeUnknown(
                    "source artifact write requires reconciliation"
                ) from None
        except PublicationConflict:
            stored = artifact_request("GET", artifact_url, evidence_token, None, None)
            _etag(stored.etag)
            if stored.data != data:
                raise PublicationConflict(
                    "source artifact conflicts with existing evidence"
                ) from None
    if previous is None:
        marker = encode_envelope(
            {
                "schema": "cloud-partition-initialization/v1",
                "source": snapshot.source,
                "partition_id": snapshot.partition_id,
                "initial_start": snapshot.start.isoformat(),
            }
        )
        try:
            written = artifact_request("PUT", marker_url, evidence_token, marker, None)
        except PublicationConflict:
            stored_marker = artifact_request("GET", marker_url, evidence_token, None, None)
            _etag(stored_marker.etag)
            if stored_marker.data == marker:
                try:
                    current, current_etag = read_cloud_checkpoint(
                        account=checkpoints.account,
                        container=checkpoints.container,
                        token=checkpoint_token,
                        source=snapshot.source,
                        partition_id=snapshot.partition_id,
                        request=checkpoint_request,
                    )
                except PublicationNotFound:
                    pass
                else:
                    if current.snapshot == snapshot:
                        return current, current_etag, False
            raise CloudInitializationUncertain(
                "initialization marker exists; independent checkpoint recovery required"
            ) from None
        try:
            _etag(written.etag)
        except ValueError:
            raise PublicationOutcomeUnknown(
                "initialization marker write requires independent recovery"
            ) from None
    return advance_cloud_checkpoint(
        account=checkpoints.account,
        container=checkpoints.container,
        token=checkpoint_token,
        snapshot=snapshot,
        expected_initial_start=expected_initial_start if previous is None else None,
        request=checkpoint_request,
    )
