import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.error import HTTPError

import pytest

from unified_ai_finops import approved_transfer, publication
from unified_ai_finops.approved_transfer import (
    reconcile_approved_artifact,
    transfer_approved_artifact,
)
from unified_ai_finops.cloud_ingestion import CloudStore
from unified_ai_finops.publication import (
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationNotFound,
    PublicationOutcomeUnknown,
)

APPROVAL_ID = "00000000-0000-0000-0000-000000000001"
CANDIDATE_ID = "00000000-0000-0000-0000-000000000002"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
PAYLOAD = b'{"rows":[{"quantity":1}]}'
APPROVAL_URL = f"https://aaa123.blob.core.windows.net/decisions/decisions/{APPROVAL_ID}.json"
CANDIDATE_URL = f"https://bbb123.blob.core.windows.net/incoming/handoff/{CANDIDATE_ID}.json"
DESTINATION_URL = f"https://ccc123.blob.core.windows.net/approved/approved/{APPROVAL_ID}.json"
OPTIONS = {
    "approval_id": APPROVAL_ID,
    "candidate_id": CANDIDATE_ID,
    "authority": CloudStore("aaa123", "decisions"),
    "authority_token": "approval-token",
    "incoming": CloudStore("bbb123", "incoming"),
    "incoming_token": "incoming-token",
    "destination": CloudStore("ccc123", "approved"),
    "destination_token": "destination-token",
}


def record():
    return {
        "schema": "curated-approval/v1",
        "decision": "approved",
        "approval_id": APPROVAL_ID,
        "candidate_id": CANDIDATE_ID,
        "candidate_account": "bbb123",
        "candidate_container": "incoming",
        "candidate_etag": '"candidate"',
        "candidate_sha256": hashlib.sha256(PAYLOAD).hexdigest(),
        "candidate_bytes": len(PAYLOAD),
        "destination_account": "ccc123",
        "destination_container": "approved",
        "valid_from": "2026-11-30T00:00:00Z",
        "expires_at": "2026-12-02T00:00:00Z",
    }


class Blobs:
    def __init__(self):
        self.blobs = {
            APPROVAL_URL: (json.dumps(record()).encode(), '"approval"'),
            CANDIDATE_URL: (PAYLOAD, '"candidate"'),
        }
        self.calls = []
        self.writes = 0

    def request(self, method, url, token, body, condition):
        self.calls.append((method, url, token, condition))
        existing = self.blobs.get(url)
        if method == "GET":
            if existing is None:
                raise PublicationNotFound("missing")
            if condition is not None and condition != existing[1]:
                raise PublicationConflict("changed")
            return ManifestResponse(*existing)
        if existing is not None or condition is not None:
            raise PublicationConflict("exists")
        self.writes += 1
        self.blobs[url] = (body, '"destination"')
        return ManifestResponse(b"", '"destination"')


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(approved_transfer, "_now", lambda: NOW)


def transfer(blobs, **changes):
    return transfer_approved_artifact(
        **(OPTIONS | changes), approval_request=blobs.request, artifact_request=blobs.request
    )


def test_approved_artifact_transfer_pins_source_and_replays_exact_bytes():
    blobs = Blobs()
    receipt = transfer(blobs)
    assert receipt.created and receipt.destination_etag == '"destination"'
    assert blobs.blobs[DESTINATION_URL][0] == PAYLOAD
    assert ("GET", CANDIDATE_URL, "incoming-token", '"candidate"') in blobs.calls
    assert ("GET", APPROVAL_URL, "approval-token", '"approval"') in blobs.calls
    assert ("PUT", DESTINATION_URL, "destination-token", None) in blobs.calls
    assert not transfer(blobs).created
    assert blobs.writes == 1


@pytest.mark.parametrize(
    "field, value",
    [
        ("decision", "denied"),
        ("candidate_id", APPROVAL_ID),
        ("candidate_account", "other123"),
        ("destination_account", "other123"),
        ("candidate_sha256", "0" * 64),
        ("candidate_bytes", 1),
        ("expires_at", "2026-12-01T00:00:00Z"),
    ],
)
def test_bad_unmatched_or_expired_approval_never_writes(field, value):
    blobs = Blobs()
    modified = record()
    modified[field] = value
    blobs.blobs[APPROVAL_URL] = (json.dumps(modified).encode(), '"approval"')
    with pytest.raises((ValueError, PublicationError)):
        transfer(blobs)
    assert DESTINATION_URL not in blobs.blobs


@pytest.mark.parametrize("body, etag", [(b"changed", '"candidate"'), (PAYLOAD, '"changed"')])
def test_changed_candidate_never_publishes(body, etag):
    blobs = Blobs()
    blobs.blobs[CANDIDATE_URL] = (body, etag)
    with pytest.raises(PublicationError):
        transfer(blobs)
    assert DESTINATION_URL not in blobs.blobs


def test_approval_changed_after_candidate_read_does_not_publish():
    blobs = Blobs()

    def changed(method, url, token, body, condition):
        if method == "GET" and url == APPROVAL_URL and condition is not None:
            blobs.blobs[APPROVAL_URL] = (b"{}", '"changed"')
        return blobs.request(method, url, token, body, condition)

    with pytest.raises(PublicationConflict):
        transfer_approved_artifact(
            **OPTIONS, approval_request=changed, artifact_request=blobs.request
        )
    assert DESTINATION_URL not in blobs.blobs


def test_missing_approval_and_unchanged_etag_with_changed_record_fail_closed():
    blobs = Blobs()
    del blobs.blobs[APPROVAL_URL]
    with pytest.raises(PublicationNotFound):
        transfer(blobs)
    assert DESTINATION_URL not in blobs.blobs

    blobs = Blobs()

    def changed(method, url, token, body, condition):
        if method == "GET" and url == APPROVAL_URL and condition is not None:
            blobs.blobs[APPROVAL_URL] = (b"{}", '"approval"')
        return blobs.request(method, url, token, body, condition)

    with pytest.raises(PublicationConflict):
        transfer_approved_artifact(
            **OPTIONS, approval_request=changed, artifact_request=blobs.request
        )
    assert DESTINATION_URL not in blobs.blobs


def test_approval_expiring_during_read_is_not_published(monkeypatch):
    blobs = Blobs()
    times = iter((NOW, NOW + timedelta(days=2)))
    monkeypatch.setattr(approved_transfer, "_now", lambda: next(times))
    with pytest.raises(PublicationError, match="not currently valid"):
        transfer(blobs)
    assert DESTINATION_URL not in blobs.blobs


def test_existing_destination_with_different_bytes_is_not_overwritten():
    blobs = Blobs()
    blobs.blobs[DESTINATION_URL] = (b"other", '"existing"')
    with pytest.raises(PublicationConflict, match="destination conflicts"):
        transfer(blobs)
    assert blobs.blobs[DESTINATION_URL][0] == b"other"
    assert blobs.writes == 0


def test_missing_destination_after_write_conflict_is_not_success():
    blobs = Blobs()

    def raced(method, url, token, body, condition):
        if method == "PUT" and url == DESTINATION_URL:
            raise PublicationConflict("changed")
        return blobs.request(method, url, token, body, condition)

    with pytest.raises(PublicationNotFound):
        transfer_approved_artifact(
            **OPTIONS, approval_request=blobs.request, artifact_request=raced
        )
    assert blobs.writes == 0


def test_unconfirmed_write_reconciles_using_existing_bytes():
    blobs = Blobs()

    def lost_etag(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        return ManifestResponse(response.data, "") if method == "PUT" else response

    with pytest.raises(PublicationOutcomeUnknown):
        transfer_approved_artifact(
            **OPTIONS, approval_request=blobs.request, artifact_request=lost_etag
        )
    assert not transfer(blobs).created
    assert blobs.writes == 1


def test_read_only_reconciliation_after_approval_expiry(monkeypatch):
    blobs = Blobs()

    def lost_etag(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        return ManifestResponse(response.data, "") if method == "PUT" else response

    with pytest.raises(PublicationOutcomeUnknown):
        transfer_approved_artifact(
            **OPTIONS, approval_request=blobs.request, artifact_request=lost_etag
        )
    monkeypatch.setattr(approved_transfer, "_now", lambda: NOW + timedelta(days=2))
    with pytest.raises(PublicationError, match="not currently valid"):
        transfer(blobs)
    calls_before = len(blobs.calls)
    observation = reconcile_approved_artifact(
        approval_id=APPROVAL_ID,
        candidate_id=CANDIDATE_ID,
        authority=OPTIONS["authority"],
        authority_token=OPTIONS["authority_token"],
        incoming=OPTIONS["incoming"],
        destination=OPTIONS["destination"],
        destination_token=OPTIONS["destination_token"],
        approval_request=blobs.request,
        artifact_request=blobs.request,
    )
    assert observation.destination_etag == '"destination"'
    assert all(call[0] == "GET" for call in blobs.calls[calls_before:])
    assert blobs.writes == 1


def test_reconciliation_missing_or_conflicting_output_never_writes():
    blobs = Blobs()
    options = {key: value for key, value in OPTIONS.items() if key != "incoming_token"}
    with pytest.raises(PublicationNotFound):
        reconcile_approved_artifact(
            **options, approval_request=blobs.request, artifact_request=blobs.request
        )
    blobs.blobs[DESTINATION_URL] = (b"other", '"destination"')
    with pytest.raises(PublicationConflict, match="destination conflicts"):
        reconcile_approved_artifact(
            **options, approval_request=blobs.request, artifact_request=blobs.request
        )
    assert blobs.writes == 0


def test_reconciliation_rejects_changed_approval():
    blobs = Blobs()
    blobs.blobs[DESTINATION_URL] = (PAYLOAD, '"destination"')

    def changed(method, url, token, body, condition):
        if method == "GET" and url == APPROVAL_URL and condition is not None:
            blobs.blobs[APPROVAL_URL] = (b"{}", '"approval"')
        return blobs.request(method, url, token, body, condition)

    options = {key: value for key, value in OPTIONS.items() if key != "incoming_token"}
    with pytest.raises(PublicationConflict):
        reconcile_approved_artifact(
            **options, approval_request=changed, artifact_request=blobs.request
        )
    assert blobs.writes == 0


def test_future_approval_is_rejected_before_candidate_read():
    blobs = Blobs()
    changed = record()
    changed["valid_from"] = "2026-12-01T00:00:01Z"
    blobs.blobs[APPROVAL_URL] = (json.dumps(changed).encode(), '"approval"')
    with pytest.raises(PublicationError, match="not currently valid"):
        transfer(blobs)
    assert all(call[1] != CANDIDATE_URL for call in blobs.calls)


def test_invalid_configuration_fails_before_network():
    blobs = Blobs()
    with pytest.raises(ValueError, match="isolated"):
        transfer(blobs, destination=replace(OPTIONS["incoming"], container="approved"))
    with pytest.raises(ValueError, match="isolated"):
        transfer(blobs, authority=replace(OPTIONS["incoming"], container="decisions"))
    with pytest.raises(ValueError, match="isolated"):
        transfer(blobs, authority=replace(OPTIONS["destination"], container="decisions"))
    with pytest.raises(ValueError, match="token"):
        transfer(blobs, incoming_token="bad token")
    assert not blobs.calls


def test_duplicate_approval_keys_and_oversized_record_are_rejected():
    blobs = Blobs()
    blobs.blobs[APPROVAL_URL] = (b'{"schema":"x","schema":"y"}', '"approval"')
    with pytest.raises(ValueError, match="invalid approval"):
        transfer(blobs)
    blobs.blobs[APPROVAL_URL] = (b" " * (16 * 1024 + 1), '"approval"')
    with pytest.raises(ValueError, match="invalid approval"):
        transfer(blobs)
    assert DESTINATION_URL not in blobs.blobs


def test_http_get_sends_if_match_and_maps_412(monkeypatch):
    seen = []

    class Opener:
        def open(self, request, timeout):
            seen.append({key.lower(): value for key, value in request.header_items()})
            if len(seen) == 2:
                raise HTTPError(request.full_url, 412, "private", {}, None)
            response = BytesIO(b"")
            response.headers = {"ETag": '"version"', "Content-Length": "0"}
            return response

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    publication._request("GET", "https://example.invalid", "synthetic-token", None, '"version"')
    with pytest.raises(PublicationConflict):
        publication._request("GET", "https://example.invalid", "synthetic-token", None, '"version"')
    assert all(headers["if-match"] == '"version"' for headers in seen)
