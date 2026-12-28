"""Transfer a bounded curated artifact referenced by an external approval record."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from .cloud_ingestion import CloudStore
from .ledger import MAX_INLINE_ARTIFACT_BYTES
from .publication import (
    MAX_MANIFEST_BYTES,
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationOutcomeUnknown,
    Transport,
    _etag,
    _request,
    _token,
    _url,
)

_FIELDS = frozenset(
    {
        "schema",
        "decision",
        "approval_id",
        "candidate_id",
        "candidate_account",
        "candidate_container",
        "candidate_etag",
        "candidate_sha256",
        "candidate_bytes",
        "destination_account",
        "destination_container",
        "valid_from",
        "expires_at",
    }
)
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_UTC_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")


@dataclass(frozen=True)
class TransferReceipt:
    approval_id: str
    candidate_id: str
    destination_etag: str
    created: bool


@dataclass(frozen=True)
class ReconciliationObservation:
    approval_id: str
    candidate_id: str
    destination_etag: str


@dataclass(frozen=True)
class _ApprovalRecord:
    approval_id: str
    candidate_id: str
    candidate_account: str
    candidate_container: str
    candidate_etag: str
    candidate_sha256: str
    candidate_bytes: int
    destination_account: str
    destination_container: str
    valid_from: datetime
    expires_at: datetime


def _approval_request(
    method: str, url: str, token: str, body: bytes | None, condition: str | None
) -> ManifestResponse:
    return _request(method, url, token, body, condition, resource="approval record")


def _transfer_request(
    method: str, url: str, token: str, body: bytes | None, condition: str | None
) -> ManifestResponse:
    return _request(
        method,
        url,
        token,
        body,
        condition,
        response_limit=MAX_INLINE_ARTIFACT_BYTES,
        resource="curated artifact",
    )


def _uuid(value: str) -> str:
    try:
        result = UUID(value)
        if result.int == 0:
            raise ValueError("nil ID")
        return str(result)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("approval and candidate IDs must be non-nil UUIDs") from None


def _root(store: CloudStore) -> str:
    return _url(store.account, store.container).removesuffix("publication/manifest.json")


def _record_text(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError("invalid record text")
    return value


def _parse_time(value: object) -> datetime:
    text = _record_text(value)
    if not _UTC_TIME.fullmatch(text):
        raise ValueError("invalid time")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _parse_approval(data: bytes) -> _ApprovalRecord:
    if not isinstance(data, bytes) or len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("invalid approval record")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        record = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(record, dict) or set(record) != _FIELDS:
            raise ValueError("invalid fields")
        if record["schema"] != "curated-approval/v1" or record["decision"] != "approved":
            raise ValueError("invalid decision")
        digest = _record_text(record["candidate_sha256"])
        if not _SHA256.fullmatch(digest):
            raise ValueError("invalid digest")
        length = record["candidate_bytes"]
        if type(length) is not int or not 1 <= length <= MAX_INLINE_ARTIFACT_BYTES:
            raise ValueError("invalid length")
        start, end = _parse_time(record["valid_from"]), _parse_time(record["expires_at"])
        if start >= end:
            raise ValueError("invalid approval interval")
        return _ApprovalRecord(
            approval_id=_record_text(record["approval_id"]),
            candidate_id=_record_text(record["candidate_id"]),
            candidate_account=_record_text(record["candidate_account"]),
            candidate_container=_record_text(record["candidate_container"]),
            candidate_etag=_etag(_record_text(record["candidate_etag"])),
            candidate_sha256=digest,
            candidate_bytes=length,
            destination_account=_record_text(record["destination_account"]),
            destination_container=_record_text(record["destination_container"]),
            valid_from=start,
            expires_at=end,
        )
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, RecursionError):
        raise ValueError("invalid approval record") from None


def _now() -> datetime:
    return datetime.now(UTC)


def _check_window(record: _ApprovalRecord) -> None:
    if not record.valid_from <= _now() < record.expires_at:
        raise PublicationError("approval is not currently valid")


def _transfer_roots(
    authority: CloudStore, incoming: CloudStore, destination: CloudStore
) -> tuple[str, str, str]:
    roots = (_root(authority), _root(incoming), _root(destination))
    if len({authority.account, incoming.account, destination.account}) != 3:
        raise ValueError("authority, incoming and destination stores must be isolated")
    return roots


def _matching_record(
    data: bytes, approval: str, candidate: str, incoming: CloudStore, destination: CloudStore
) -> _ApprovalRecord:
    record = _parse_approval(data)
    expected = {
        "approval_id": approval,
        "candidate_id": candidate,
        "candidate_account": incoming.account,
        "candidate_container": incoming.container,
        "destination_account": destination.account,
        "destination_container": destination.container,
    }
    if any(getattr(record, key) != value for key, value in expected.items()):
        raise ValueError("approval record does not match the requested transfer")
    return record


def _matches_artifact(data: bytes, record: _ApprovalRecord) -> bool:
    return (
        isinstance(data, bytes)
        and len(data) == record.candidate_bytes
        and hmac.compare_digest(hashlib.sha256(data).hexdigest(), record.candidate_sha256)
    )


def _check_approval_unchanged(
    *, response: ManifestResponse, url: str, token: str, request: Transport
) -> None:
    etag = _etag(response.etag)
    checked = request("GET", url, token, None, etag)
    if _etag(checked.etag) != etag or checked.data != response.data:
        raise PublicationConflict("approval record changed during transfer")


def transfer_approved_artifact(
    *,
    approval_id: str,
    candidate_id: str,
    authority: CloudStore,
    authority_token: str,
    incoming: CloudStore,
    incoming_token: str,
    destination: CloudStore,
    destination_token: str,
    approval_request: Transport = _approval_request,
    artifact_request: Transport = _transfer_request,
) -> TransferReceipt:
    """Copy an independently approved artifact without authorizing the approval.

    The operator must independently enforce authority separation, locked
    retention, scoped RBAC and networking, and validate the minimized data.
    Record contents, caller-supplied tokens and checksums are not authorization.
    """
    approval = _uuid(approval_id)
    candidate = _uuid(candidate_id)
    authority_root, incoming_root, destination_root = _transfer_roots(
        authority, incoming, destination
    )
    for token in (authority_token, incoming_token, destination_token):
        _token(token)

    approval_url = f"{authority_root}decisions/{approval}.json"
    candidate_url = f"{incoming_root}handoff/{candidate}.json"
    destination_url = f"{destination_root}approved/{approval}.json"
    response = approval_request("GET", approval_url, authority_token, None, None)
    _etag(response.etag)
    record = _matching_record(response.data, approval, candidate, incoming, destination)
    _check_window(record)

    candidate_etag = record.candidate_etag
    source = artifact_request("GET", candidate_url, incoming_token, None, candidate_etag)
    if _etag(source.etag) != candidate_etag or not _matches_artifact(source.data, record):
        raise PublicationError("candidate does not match the approved artifact")

    _check_approval_unchanged(
        response=response, url=approval_url, token=authority_token, request=approval_request
    )
    _check_window(record)
    try:
        written = artifact_request("PUT", destination_url, destination_token, source.data, None)
    except PublicationConflict:
        existing = artifact_request("GET", destination_url, destination_token, None, None)
        if existing.data != source.data:
            raise PublicationConflict("destination conflicts with approved artifact") from None
        return TransferReceipt(approval, candidate, _etag(existing.etag), False)
    try:
        return TransferReceipt(approval, candidate, _etag(written.etag), True)
    except ValueError:
        raise PublicationOutcomeUnknown("approved transfer requires reconciliation") from None


def reconcile_approved_artifact(
    *,
    approval_id: str,
    candidate_id: str,
    authority: CloudStore,
    authority_token: str,
    incoming: CloudStore,
    destination: CloudStore,
    destination_token: str,
    approval_request: Transport = _approval_request,
    artifact_request: Transport = _transfer_request,
) -> ReconciliationObservation:
    """Observe matching destination bytes without writing or proving transfer authorization."""
    approval = _uuid(approval_id)
    candidate = _uuid(candidate_id)
    authority_root, _, destination_root = _transfer_roots(authority, incoming, destination)
    _token(authority_token)
    _token(destination_token)
    approval_url = f"{authority_root}decisions/{approval}.json"
    response = approval_request("GET", approval_url, authority_token, None, None)
    _etag(response.etag)
    record = _matching_record(response.data, approval, candidate, incoming, destination)
    output = artifact_request(
        "GET", f"{destination_root}approved/{approval}.json", destination_token, None, None
    )
    etag = _etag(output.etag)
    if not _matches_artifact(output.data, record):
        raise PublicationConflict("destination conflicts with approved artifact")
    _check_approval_unchanged(
        response=response, url=approval_url, token=authority_token, request=approval_request
    )
    return ReconciliationObservation(approval, candidate, etag)
