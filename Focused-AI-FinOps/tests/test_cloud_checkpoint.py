import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import pytest

from unified_ai_finops import publication
from unified_ai_finops.cloud_checkpoint import advance_cloud_checkpoint, read_cloud_checkpoint
from unified_ai_finops.ledger import Snapshot
from unified_ai_finops.publication import (
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationNotFound,
    PublicationOutcomeUnknown,
)

PARTITION = "00000000-0000-0000-0000-000000000001"
ARTIFACT = "00000000-0000-0000-0000-000000000002"
NEXT_ARTIFACT = "00000000-0000-0000-0000-000000000003"
START = datetime(2026, 12, 1, tzinfo=UTC)
DAY = timedelta(days=1)
OPTIONS = {"account": "abc123", "container": "collection", "token": "synthetic-token"}
SNAPSHOT = Snapshot("foundry", PARTITION, START, START + DAY, 1, ARTIFACT, 3)


class Blob:
    def __init__(self):
        self.data = None
        self.etag = None
        self.puts = 0

    def request(self, method, url, token, body, condition):
        assert (
            url
            == f"https://abc123.blob.core.windows.net/collection/checkpoints/foundry/{PARTITION}.json"
        )
        assert token == "synthetic-token"
        if method == "GET":
            if self.data is None:
                raise PublicationNotFound("missing")
            return ManifestResponse(self.data, self.etag)
        if condition != self.etag:
            raise PublicationConflict("conflict")
        self.puts += 1
        self.data = body
        self.etag = f'"{self.puts}"'
        return ManifestResponse(b"", self.etag)


def test_conditional_contiguous_advance_and_exact_replay():
    blob = Blob()
    first, etag, wrote = advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=blob.request
    )
    assert (first.snapshot, first.generation, etag, wrote) == (SNAPSHOT, 1, '"1"', True)
    assert advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request) == (
        first,
        etag,
        False,
    )
    second = replace(SNAPSHOT, start=START + DAY, end=START + 2 * DAY, artifact_id=NEXT_ARTIFACT)
    result, etag, wrote = advance_cloud_checkpoint(**OPTIONS, snapshot=second, request=blob.request)
    assert (result.snapshot, result.generation, etag, wrote) == (second, 2, '"2"', True)
    assert blob.puts == 2
    with pytest.raises(ValueError, match="contiguous"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request)


def test_initial_boundary_accepts_folded_local_time():
    local = datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=1)
    start = local.astimezone(UTC)
    snapshot = replace(SNAPSHOT, start=start, end=start + DAY)
    checkpoint, _, created = advance_cloud_checkpoint(
        **OPTIONS, snapshot=snapshot, expected_initial_start=local, request=Blob().request
    )
    assert created and checkpoint.snapshot.start == start


@pytest.mark.parametrize(
    "snapshot, message",
    [
        (replace(SNAPSHOT, start=START + 2 * DAY, end=START + 3 * DAY), "contiguous"),
        (replace(SNAPSHOT, row_count=4), "conflicting replay"),
        (replace(SNAPSHOT, start=START + DAY, end=START + 2 * DAY), "different artifacts"),
    ],
)
def test_no_gap_overlap_conflicting_replay_or_reused_latest_artifact(snapshot, message):
    blob = Blob()
    advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=blob.request
    )
    with pytest.raises(ValueError, match=message):
        advance_cloud_checkpoint(**OPTIONS, snapshot=snapshot, request=blob.request)
    assert blob.puts == 1


def test_ambiguous_write_reconciles_exact_replay_without_second_write():
    blob = Blob()

    def lost_response(method, url, token, body, condition):
        response = blob.request(method, url, token, body, condition)
        if method == "PUT":
            raise PublicationOutcomeUnknown("network")
        return response

    with pytest.raises(PublicationOutcomeUnknown):
        advance_cloud_checkpoint(
            **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=lost_response
        )
    checkpoint, etag, wrote = advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, request=blob.request
    )
    assert (checkpoint.snapshot, etag, wrote, blob.puts) == (SNAPSHOT, '"1"', False, 1)


def test_concurrent_writer_conflict_does_not_overwrite_winner():
    blob = Blob()

    def race(method, url, token, body, condition):
        if method == "PUT":
            winner = json.loads(body)
            winner["artifact_id"] = NEXT_ARTIFACT
            blob.request(method, url, token, json.dumps(winner).encode(), condition)
        return blob.request(method, url, token, body, condition)

    with pytest.raises(PublicationConflict):
        advance_cloud_checkpoint(
            **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=race
        )
    assert blob.puts == 1
    assert json.loads(blob.data)["artifact_id"] == NEXT_ARTIFACT


def test_identical_concurrent_writer_is_recognized_as_replay():
    blob = Blob()

    def race(method, url, token, body, condition):
        if method == "PUT":
            blob.request(method, url, token, body, condition)
        return blob.request(method, url, token, body, condition)

    checkpoint, etag, wrote = advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=race
    )
    assert (checkpoint.snapshot, etag, wrote, blob.puts) == (SNAPSHOT, '"1"', False, 1)


def test_malformed_wrong_partition_and_read_failures_never_write():
    blob = Blob()
    advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=blob.request
    )
    good = json.loads(blob.data)
    good["partition_id"] = NEXT_ARTIFACT
    blob.data = json.dumps(good).encode()
    with pytest.raises(ValueError, match="different partition"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request)
    blob.data = b'{"schema":"one","schema":"two"}'
    with pytest.raises(ValueError, match="invalid cloud checkpoint"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request)
    blob.data = b"[" * 16000
    with pytest.raises(ValueError, match="invalid cloud checkpoint"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request)

    def denied(*_args):
        raise PublicationError("denied")

    with pytest.raises(PublicationError, match="denied"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=denied)
    assert blob.puts == 1


def test_missing_checkpoint_requires_explicit_matching_initial_boundary():
    blob = Blob()
    with pytest.raises(PublicationNotFound):
        read_cloud_checkpoint(
            **OPTIONS, source="foundry", partition_id=PARTITION, request=blob.request
        )
    with pytest.raises(PublicationNotFound, match="initialization"):
        advance_cloud_checkpoint(**OPTIONS, snapshot=SNAPSHOT, request=blob.request)
    with pytest.raises(ValueError, match="initial checkpoint start"):
        advance_cloud_checkpoint(
            **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START + DAY, request=blob.request
        )
    assert blob.puts == 0


def test_future_cloud_checkpoint_is_rejected_before_storage():
    blob = Blob()
    start = datetime.now(UTC) + timedelta(days=2)
    future = replace(SNAPSHOT, start=start, end=start + DAY)
    with pytest.raises(ValueError, match="future"):
        advance_cloud_checkpoint(
            **OPTIONS, snapshot=future, expected_initial_start=start, request=blob.request
        )
    assert blob.puts == 0


def test_read_checkpoint_returns_the_stored_generation_without_writing():
    blob = Blob()
    expected, etag, _ = advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=blob.request
    )
    assert read_cloud_checkpoint(
        **OPTIONS, source="foundry", partition_id=PARTITION, request=blob.request
    ) == (expected, etag)
    assert blob.puts == 1


def test_missing_put_etag_requires_reconciliation():
    blob = Blob()

    def missing_etag(method, url, token, body, condition):
        response = blob.request(method, url, token, body, condition)
        return ManifestResponse(response.data, "") if method == "PUT" else response

    with pytest.raises(PublicationOutcomeUnknown):
        advance_cloud_checkpoint(
            **OPTIONS, snapshot=SNAPSHOT, expected_initial_start=START, request=missing_etag
        )
    checkpoint, etag, wrote = advance_cloud_checkpoint(
        **OPTIONS, snapshot=SNAPSHOT, request=blob.request
    )
    assert (checkpoint.snapshot, etag, wrote, blob.puts) == (SNAPSHOT, '"1"', False, 1)


def test_get_404_is_distinct_from_denial(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(
                request.full_url, 404, "private", {"x-ms-error-code": "BlobNotFound"}, None
            )

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationNotFound):
        publication._request("GET", "https://example.invalid", "synthetic-token", None, None)


@pytest.mark.parametrize("error_code", ["ContainerNotFound", "ResourceNotFound", None])
def test_unrecognized_404_cannot_initialize_checkpoint(monkeypatch, error_code):
    class Opener:
        def open(self, request, timeout):
            headers = {"x-ms-error-code": error_code} if error_code else {}
            raise HTTPError(request.full_url, 404, "private", headers, None)

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    with pytest.raises(PublicationError, match="HTTP 404") as error:
        publication._request("GET", "https://example.invalid", "synthetic-token", None, None)
    assert not isinstance(error.value, PublicationNotFound)


def test_invalid_snapshot_is_rejected_before_io():
    with pytest.raises(ValueError):
        advance_cloud_checkpoint(
            **OPTIONS,
            snapshot=replace(SNAPSHOT, start=START.replace(tzinfo=None)),
            request=lambda *_: pytest.fail("must not send"),
        )
