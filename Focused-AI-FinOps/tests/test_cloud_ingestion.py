import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from threading import Barrier, Lock
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import pytest

from unified_ai_finops import publication
from unified_ai_finops.cloud_checkpoint import CloudCheckpoint, _body
from unified_ai_finops.cloud_ingestion import (
    CloudEvidenceUncertain,
    CloudInitializationUncertain,
    CloudStore,
    _artifact_request,
    read_cloud_source_snapshot,
    store_cloud_snapshot,
)
from unified_ai_finops.collection_runner import (
    CollectionBatchError,
    CollectionJob,
    StorageAccess,
    run_collection_batch,
)
from unified_ai_finops.publication import (
    ManifestResponse,
    PublicationConflict,
    PublicationError,
    PublicationNotFound,
    PublicationOutcomeUnknown,
)
from unified_ai_finops.sources import foundry_checkpoint, github_checkpoint
from unified_ai_finops.sources.errors import SourceTransientError
from unified_ai_finops.sources.foundry import COLUMNS
from unified_ai_finops.sources.foundry_scopes import FoundryScope, ScopeResult
from unified_ai_finops.sources.github_config import GitHubFeed, GitHubFeedResult
from unified_ai_finops.sources.m365_checkpoint import M365UserFeedResult

TENANT = "00000000-0000-0000-0000-000000000001"
WORKSPACE = "00000000-0000-0000-0000-000000000002"
ARTIFACT = "00000000-0000-0000-0000-000000000003"
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
DAY = date(2020, 7, 1)
START = datetime(2020, 7, 1, tzinfo=UTC)
OPTIONS = {
    "artifact_id": ARTIFACT,
    "revision": 1,
    "evidence": CloudStore("abc123", "evidence"),
    "evidence_token": "evidence-token",
    "checkpoints": CloudStore("abc123", "checkpoints"),
    "checkpoint_token": "checkpoint-token",
    "expected_initial_start": START,
}


def foundry_result():
    row = dict.fromkeys(COLUMNS)
    row.update(
        TimeGenerated=START.isoformat(),
        ResourceId=RESOURCE,
        Category="RequestResponse",
        PromptTokens=2,
    )
    return ScopeResult(
        FoundryScope(TENANT, WORKSPACE, (RESOURCE,)),
        START,
        START + timedelta(days=1),
        "complete",
        (row,),
    )


def github_result():
    feed = GitHubFeed(
        scope_kind="enterprise",
        scope_name="example",
        report="ai_credit",
        effective_from=date(2020, 1, 1),
        effective_to=date(2021, 1, 1),
    )
    return GitHubFeedResult(
        feed,
        DAY,
        "complete",
        (
            {
                "product": "Copilot",
                "sku": "demo",
                "model": "demo",
                "unitType": "credits",
                "pricePerUnit": Decimal("0.1"),
                "grossQuantity": 3,
                "grossAmount": Decimal("0.3"),
                "discountQuantity": 0,
                "discountAmount": 0,
                "netQuantity": 3,
                "netAmount": Decimal("0.3"),
                "tokenUsageStatus": "historically_incomplete",
            },
        ),
    )


class Blobs:
    def __init__(self):
        self.blobs = {}
        self.calls = []
        self.versions = 0

    def request(self, method, url, token, body, condition):
        self.calls.append((method, url, token))
        existing = self.blobs.get(url)
        if method == "GET":
            if existing is None:
                raise PublicationNotFound("missing")
            return ManifestResponse(*existing)
        if (existing is not None and condition != existing[1]) or (
            existing is None and condition is not None
        ):
            raise PublicationConflict("conflict")
        self.versions += 1
        etag = f'"{self.versions}"'
        self.blobs[url] = (body, etag)
        return ManifestResponse(b"", etag)


def store(result, blobs, **changes):
    return store_cloud_snapshot(
        result=result,
        artifact_request=blobs.request,
        checkpoint_request=blobs.request,
        **(OPTIONS | changes),
    )


@pytest.mark.parametrize(
    "result, source",
    [
        (foundry_result(), "foundry"),
        (github_result(), "github"),
        (
            M365UserFeedResult(
                TENANT,
                DAY,
                "complete",
                (
                    {
                        "userId": WORKSPACE,
                        "unit": "copilotCredit",
                        "consumedQuantity": Decimal("3.25"),
                    },
                ),
            ),
            "m365",
        ),
    ],
)
def test_source_artifact_is_persisted_before_checkpoint_and_exact_replay(result, source):
    blobs = Blobs()
    checkpoint, _, created = store(result, blobs)
    assert created and checkpoint.snapshot.source == source
    puts = [(url, token) for method, url, token in blobs.calls if method == "PUT"]
    assert len(puts) == 3
    assert f"/evidence/snapshots/{source}/" in puts[0][0]
    assert puts[0][1] == "evidence-token"
    assert f"/evidence/initializations/{source}/" in puts[1][0]
    assert puts[1][1] == "evidence-token"
    assert f"/checkpoints/checkpoints/{source}/" in puts[2][0]
    assert puts[2][1] == "checkpoint-token"
    artifact = json.loads(blobs.blobs[puts[0][0]][0])
    assert artifact["snapshot"]["artifact_id"] == ARTIFACT
    assert artifact["snapshot"]["row_count"] == checkpoint.snapshot.row_count
    assert artifact["source_payload"]["schema"].endswith("/v1")
    expected = (
        replace(result, scope=replace(result.scope, resource_ids=(RESOURCE.lower(),)))
        if isinstance(result, ScopeResult)
        else result
    )
    assert (
        read_cloud_source_snapshot(
            snapshot=checkpoint.snapshot,
            evidence=OPTIONS["evidence"],
            evidence_token="evidence-token",
            artifact_request=blobs.request,
        )
        == expected
    )
    assert not store(result, blobs)[2]
    assert blobs.versions == 3


@pytest.mark.parametrize("status", ["incomplete", "denied", "failed"])
def test_noncomplete_results_never_contact_storage(status):
    blobs = Blobs()
    with pytest.raises(ValueError, match="only complete"):
        store(replace(foundry_result(), status=status), blobs)
    assert not blobs.calls


@pytest.mark.parametrize(
    "result",
    [replace(github_result(), status="incomplete"), M365UserFeedResult(TENANT, DAY, "failed", ())],
)
def test_noncomplete_github_and_m365_never_contact_storage(result):
    blobs = Blobs()
    with pytest.raises(ValueError, match="only complete"):
        store(result, blobs)
    assert not blobs.calls


def test_conflicting_artifact_does_not_advance_checkpoint():
    blobs = Blobs()
    original = foundry_result()
    store(original, blobs)
    changed = foundry_result()
    changed.rows[0]["PromptTokens"] = 3
    with pytest.raises(PublicationConflict, match="conflicts with existing evidence"):
        store(changed, blobs)
    assert blobs.versions == 3


def test_replay_does_not_recreate_missing_artifact():
    blobs = Blobs()
    store(foundry_result(), blobs)
    evidence_url = next(url for url in blobs.blobs if "/snapshots/" in url)
    del blobs.blobs[evidence_url]
    with pytest.raises(
        CloudEvidenceUncertain, match="checkpoint references missing source evidence"
    ):
        store(foundry_result(), blobs)
    assert evidence_url not in blobs.blobs
    assert blobs.versions == 3


@pytest.mark.parametrize("corrupt", [False, True])
def test_next_window_requires_valid_prior_evidence(corrupt):
    blobs = Blobs()
    original = foundry_result()
    checkpoint, _, _ = store(original, blobs)
    evidence_url = next(url for url in blobs.blobs if "/snapshots/" in url)
    if corrupt:
        blobs.blobs[evidence_url] = (b"{}", blobs.blobs[evidence_url][1])
    else:
        del blobs.blobs[evidence_url]
    start = original.end
    row = dict(original.rows[0], TimeGenerated=start.isoformat())
    later = replace(original, start=start, end=start + timedelta(days=1), rows=(row,))
    with pytest.raises(CloudEvidenceUncertain):
        store(later, blobs, artifact_id=TENANT, expected_initial_start=None)
    assert blobs.versions == 3
    checkpoint_url = next(url for url in blobs.blobs if "/checkpoints/" in url)
    assert (
        json.loads(blobs.blobs[checkpoint_url][0])["artifact_id"] == checkpoint.snapshot.artifact_id
    )


def test_initial_boundary_accepts_folded_local_time():
    local = datetime(2020, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=1)
    start = local.astimezone(UTC)
    original = foundry_result()
    row = dict(original.rows[0], TimeGenerated=start.isoformat())
    result = replace(original, start=start, end=start + timedelta(days=1), rows=(row,))
    checkpoint, _, created = store(result, Blobs(), expected_initial_start=local)
    assert created and checkpoint.snapshot.start == start


def test_unknown_evidence_write_reconciles_before_checkpoint():
    blobs = Blobs()

    def lost_response(method, url, token, body, condition):
        result = blobs.request(method, url, token, body, condition)
        if method == "PUT":
            raise PublicationOutcomeUnknown("unknown")
        return result

    with pytest.raises(PublicationOutcomeUnknown):
        store_cloud_snapshot(
            result=foundry_result(),
            artifact_request=lost_response,
            checkpoint_request=blobs.request,
            **OPTIONS,
        )
    assert blobs.versions == 1
    assert store(foundry_result(), blobs)[2]
    assert blobs.versions == 3


def test_evidence_without_put_etag_requires_reconciliation():
    blobs = Blobs()

    def missing_etag(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        return ManifestResponse(response.data, "") if method == "PUT" else response

    with pytest.raises(PublicationOutcomeUnknown):
        store_cloud_snapshot(
            result=foundry_result(),
            artifact_request=missing_etag,
            checkpoint_request=blobs.request,
            **OPTIONS,
        )
    assert blobs.versions == 1
    assert store(foundry_result(), blobs)[2]
    assert blobs.versions == 3


def test_checkpoint_failure_after_initialization_requires_independent_recovery():
    blobs = Blobs()

    def denied(method, url, token, body, condition):
        if method == "PUT":
            raise PublicationError("denied")
        return blobs.request(method, url, token, body, condition)

    with pytest.raises(PublicationError, match="denied"):
        store_cloud_snapshot(
            result=foundry_result(),
            artifact_request=blobs.request,
            checkpoint_request=denied,
            **OPTIONS,
        )
    assert blobs.versions == 2
    with pytest.raises(CloudInitializationUncertain, match="independent checkpoint recovery"):
        store(foundry_result(), blobs)
    assert blobs.versions == 2


def test_unknown_initialization_marker_write_fails_closed_on_retry():
    blobs = Blobs()

    def lost_marker_response(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        if method == "PUT" and "/initializations/" in url:
            raise PublicationOutcomeUnknown("unknown")
        return response

    with pytest.raises(PublicationOutcomeUnknown):
        store_cloud_snapshot(
            result=foundry_result(),
            artifact_request=lost_marker_response,
            checkpoint_request=blobs.request,
            **OPTIONS,
        )
    assert blobs.versions == 2
    with pytest.raises(CloudInitializationUncertain, match="independent checkpoint recovery"):
        store(foundry_result(), blobs)
    assert blobs.versions == 2


def test_marker_race_with_identical_completed_checkpoint_returns_replay():
    blobs = Blobs()
    result = foundry_result()
    validated = foundry_checkpoint._validate_result(result)
    snapshot = foundry_checkpoint._snapshot_for(validated, ARTIFACT, 1)

    def race(method, url, token, body, condition):
        if method == "PUT" and "/initializations/" in url:
            blobs.request(method, url, token, body, condition)
            checkpoint_url = (
                f"https://abc123.blob.core.windows.net/checkpoints/checkpoints/"
                f"foundry/{snapshot.partition_id}.json"
            )
            blobs.request(
                "PUT", checkpoint_url, "checkpoint-token", _body(CloudCheckpoint(snapshot, 1)), None
            )
        return blobs.request(method, url, token, body, condition)

    checkpoint, _, created = store_cloud_snapshot(
        result=result,
        artifact_request=race,
        checkpoint_request=blobs.request,
        **OPTIONS,
    )
    assert checkpoint.snapshot == snapshot
    assert not created and blobs.versions == 3


def test_concurrent_initializers_publish_only_one_checkpoint():
    class ConcurrentBlobs(Blobs):
        def __init__(self):
            super().__init__()
            self.lock = Lock()
            self.marker_puts = Barrier(2, timeout=5)

        def request(self, method, url, token, body, condition):
            if method == "PUT" and "/initializations/" in url:
                self.marker_puts.wait()
            with self.lock:
                return super().request(method, url, token, body, condition)

    blobs = ConcurrentBlobs()

    def initialize(_):
        try:
            return store(foundry_result(), blobs)
        except CloudInitializationUncertain:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(initialize, range(2)))
    assert sum(result is not None and result[2] for result in results) == 1
    assert blobs.versions == 3
    assert not store(foundry_result(), blobs)[2]


def test_deleted_checkpoint_cannot_be_reinitialized_with_existing_marker():
    blobs = Blobs()
    store(foundry_result(), blobs)
    checkpoint_url = next(url for url in blobs.blobs if "/checkpoints/" in url)
    del blobs.blobs[checkpoint_url]
    with pytest.raises(CloudInitializationUncertain, match="independent checkpoint recovery"):
        store(foundry_result(), blobs)
    assert blobs.versions == 3


@pytest.mark.parametrize("corrupt", [False, True])
def test_existing_checkpoint_requires_valid_initialization_marker(corrupt):
    blobs = Blobs()
    store(foundry_result(), blobs)
    marker_url = next(url for url in blobs.blobs if "/initializations/" in url)
    if corrupt:
        _, etag = blobs.blobs[marker_url]
        blobs.blobs[marker_url] = (b'{"schema":"wrong"}', etag)
    else:
        del blobs.blobs[marker_url]
    with pytest.raises(CloudInitializationUncertain, match="independent checkpoint recovery"):
        store(foundry_result(), blobs)
    assert blobs.versions == 3


def test_gap_is_rejected_before_another_evidence_write():
    blobs = Blobs()
    store(foundry_result(), blobs)
    original = foundry_result()
    start = START + timedelta(days=2)
    row = dict(original.rows[0], TimeGenerated=start.isoformat())
    later = replace(original, start=start, end=start + timedelta(days=1), rows=(row,))
    with pytest.raises(ValueError, match="contiguous"):
        store(later, blobs, artifact_id=TENANT, expected_initial_start=None)
    assert blobs.versions == 3


def test_next_contiguous_window_reuses_initialization_marker():
    blobs = Blobs()
    store(foundry_result(), blobs)
    original = foundry_result()
    start = START + timedelta(days=1)
    row = dict(original.rows[0], TimeGenerated=start.isoformat())
    later = replace(original, start=start, end=start + timedelta(days=1), rows=(row,))
    checkpoint, _, created = store(later, blobs, artifact_id=TENANT, expected_initial_start=None)
    assert created and checkpoint.generation == 2 and checkpoint.snapshot.start == start
    assert blobs.versions == 5
    assert sum("/initializations/" in url for url in blobs.blobs) == 1


def test_read_rejects_artifact_with_inconsistent_checkpoint_metadata():
    blobs = Blobs()
    checkpoint, _, _ = store(foundry_result(), blobs)
    evidence_url = next(url for url in blobs.blobs if "/evidence/" in url)
    body, etag = blobs.blobs[evidence_url]
    envelope = json.loads(body)
    envelope["source_payload"]["rows"] = []
    blobs.blobs[evidence_url] = (
        json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode(),
        etag,
    )
    with pytest.raises(ValueError, match="does not match checkpoint"):
        read_cloud_source_snapshot(
            snapshot=checkpoint.snapshot,
            evidence=OPTIONS["evidence"],
            evidence_token="evidence-token",
            artifact_request=blobs.request,
        )
    envelope["snapshot"]["revision"] = 2
    blobs.blobs[evidence_url] = (
        json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode(),
        etag,
    )
    with pytest.raises(ValueError, match="invalid cloud source artifact"):
        read_cloud_source_snapshot(
            snapshot=checkpoint.snapshot,
            evidence=OPTIONS["evidence"],
            evidence_token="evidence-token",
            artifact_request=blobs.request,
        )


def test_invalid_store_configuration_fails_before_network():
    blobs = Blobs()
    with pytest.raises(ValueError, match="different containers"):
        store(foundry_result(), blobs, checkpoints=OPTIONS["evidence"])
    with pytest.raises(ValueError, match="initial checkpoint start"):
        store(foundry_result(), blobs, expected_initial_start=START + timedelta(days=1))
    with pytest.raises(ValueError, match="token"):
        store(foundry_result(), blobs, checkpoint_token="bad token")
    assert not blobs.calls


def test_real_artifact_transport_allows_bounded_payloads_larger_than_a_manifest(monkeypatch):
    body = b"x" * 20_000

    class Opener:
        def open(self, request, timeout):
            assert request.method == "GET"
            response = BytesIO(body)
            response.headers = {"ETag": '"1"', "Content-Length": str(len(body))}
            return response

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    response = _artifact_request("GET", "https://example.invalid", "synthetic-token", None, None)
    assert response.data == body


def test_full_flow_uses_conditional_http_headers_and_blob_not_found(monkeypatch):
    stored = {}
    seen = []

    class Opener:
        def open(self, request, timeout):
            headers = {key.lower(): value for key, value in request.header_items()}
            url = request.full_url
            seen.append((request.method, url, headers))
            entry = stored.get(url)
            if request.method == "GET":
                if entry is None:
                    raise HTTPError(url, 404, "private", {"x-ms-error-code": "BlobNotFound"}, None)
                body, etag = entry
            else:
                condition = headers.get("if-match")
                if headers.get("if-none-match") != "*" or entry is not None or condition:
                    raise HTTPError(url, 412, "private", {}, None)
                body = b""
                etag = f'"{len(stored) + 1}"'
                stored[url] = (request.data, etag)
            response = BytesIO(body)
            response.headers = {"ETag": etag, "Content-Length": str(len(body))}
            return response

    monkeypatch.setattr(publication, "build_opener", lambda *_args: Opener())
    assert store_cloud_snapshot(result=foundry_result(), **OPTIONS)[2]
    assert not store_cloud_snapshot(result=foundry_result(), **OPTIONS)[2]
    puts = [(url, headers) for method, url, headers in seen if method == "PUT"]
    assert len(puts) == 3
    assert all(headers["if-none-match"] == "*" for _, headers in puts)
    assert all(headers["x-ms-blob-type"] == "BlockBlob" for _, headers in puts)


def collection_job(result, artifact_id):
    module = foundry_checkpoint if isinstance(result, ScopeResult) else github_checkpoint
    snapshot = module._snapshot_for(module._validate_result(result), artifact_id, 1)
    return CollectionJob(
        snapshot.source,
        snapshot.partition_id,
        snapshot.start,
        snapshot.end,
        snapshot.artifact_id,
        initialize=True,
    )


def test_collection_runner_stores_complete_results_and_replays():
    blobs = Blobs()
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )
    arguments = {
        "jobs": (job,),
        "collect": lambda _: result,
        "storage_for": lambda _: access,
        "artifact_request": blobs.request,
        "checkpoint_request": blobs.request,
    }
    outcome = run_collection_batch(**arguments)[0]
    assert outcome.status == "complete"
    assert outcome.checkpoint is not None
    assert outcome.checkpoint.snapshot.partition_id == job.partition_id
    assert run_collection_batch(**arguments)[0].status == "replayed"
    assert blobs.versions == 3
    assert "evidence-token" not in repr(access)
    assert "checkpoint-token" not in repr(access)


@pytest.mark.parametrize("as_result", [False, True])
def test_collection_runner_preserves_retry_after_for_transient_failures(as_result):
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def collect(_):
        if as_result:
            return replace(result, status="failed", rows=(), retry_after=100)
        raise SourceTransientError("throttled", retry_after=100)

    outcome = run_collection_batch(
        jobs=(job,),
        collect=collect,
        storage_for=lambda _: access,
    )[0]
    assert outcome.status == "failed"
    assert outcome.retry_after == 100


def test_collection_runner_requires_reconciliation_when_replay_evidence_is_missing():
    blobs = Blobs()
    result = foundry_result()
    store(result, blobs)
    evidence_url = next(url for url in blobs.blobs if "/snapshots/" in url)
    del blobs.blobs[evidence_url]
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )
    outcome = run_collection_batch(
        jobs=(job,),
        collect=lambda _: result,
        storage_for=lambda _: access,
        artifact_request=blobs.request,
        checkpoint_request=blobs.request,
    )[0]
    assert outcome.status == "reconciliation_required"
    assert outcome.checkpoint is None


@pytest.mark.parametrize(
    "corruption",
    ["checkpoint", "checkpoint_etag", "evidence", "evidence_row", "marker_etag", "replay_evidence"],
)
def test_collection_runner_requires_reconciliation_for_corrupt_stored_state(corruption):
    blobs = Blobs()
    original = foundry_result()
    store(original, blobs)
    if corruption.startswith("checkpoint"):
        url = next(url for url in blobs.blobs if "/checkpoints/" in url)
    elif corruption == "marker_etag":
        url = next(url for url in blobs.blobs if "/initializations/" in url)
    else:
        url = next(url for url in blobs.blobs if "/snapshots/" in url)
    data, etag = blobs.blobs[url]
    if corruption.endswith("etag"):
        etag = ""
    elif corruption == "evidence_row":
        envelope = json.loads(data)
        envelope["source_payload"]["rows"][0]["PromptTokens"] = -1
        data = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()
    else:
        data = b"{}"
    blobs.blobs[url] = (data, etag)

    if corruption == "replay_evidence":
        result = original
        job = collection_job(result, ARTIFACT)
    else:
        start = original.end
        row = dict(original.rows[0], TimeGenerated=start.isoformat())
        result = replace(original, start=start, end=start + timedelta(days=1), rows=(row,))
        job = replace(collection_job(result, TENANT), initialize=False)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )
    outcome = run_collection_batch(
        jobs=(job,),
        collect=lambda _: result,
        storage_for=lambda _: access,
        artifact_request=blobs.request,
        checkpoint_request=blobs.request,
    )[0]
    assert outcome.status == "reconciliation_required"
    assert outcome.checkpoint is None
    assert blobs.versions == 3


def test_collection_runner_isolates_incomplete_and_mismatched_results():
    blobs = Blobs()
    foundry = foundry_result()
    github = github_result()
    first = collection_job(foundry, ARTIFACT)
    second = collection_job(github, WORKSPACE)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def collect(job):
        return replace(foundry, status="denied", rows=()) if job == first else github

    outcomes = run_collection_batch(
        jobs=(first, second),
        collect=collect,
        storage_for=lambda _: access,
        artifact_request=blobs.request,
        checkpoint_request=blobs.request,
    )
    assert [outcome.status for outcome in outcomes] == ["denied", "complete"]
    assert all("/github/" in url for url in blobs.blobs if "/snapshots/" in url)

    calls = len(blobs.calls)
    outcome = run_collection_batch(
        jobs=(first,),
        collect=lambda _: github,
        storage_for=lambda _: access,
        artifact_request=blobs.request,
        checkpoint_request=blobs.request,
    )[0]
    assert outcome.status == "invalid_result"
    assert len(blobs.calls) == calls


def test_collection_runner_prevalidates_jobs_before_callbacks():
    job = collection_job(foundry_result(), ARTIFACT)
    calls = []

    def collect(item):
        calls.append(item)
        return foundry_result()

    with pytest.raises(ValueError, match="distinct partitions"):
        run_collection_batch(jobs=(job, job), collect=collect, storage_for=lambda _: None)
    with pytest.raises(ValueError, match="max_workers"):
        run_collection_batch(
            jobs=(job,), collect=collect, storage_for=lambda _: None, max_workers=9
        )
    assert calls == []


def test_collection_runner_rejects_partial_or_malformed_rows_without_storage():
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    callbacks = []

    def storage(_):
        callbacks.append(True)
        raise AssertionError("storage must not be used")

    partial = replace(result, status="incomplete")
    malformed = replace(result, rows=(dict(result.rows[0], PromptTokens=-1),))
    for candidate in (partial, malformed):
        outcome = run_collection_batch(
            jobs=(job,), collect=lambda _, selected=candidate: selected, storage_for=storage
        )[0]
        assert outcome.status == "invalid_result"
    assert not callbacks


def test_collection_runner_runs_distinct_partitions_concurrently_in_input_order():
    blobs = Blobs()
    lock = Lock()
    barrier = Barrier(2, timeout=5)
    foundry, github = foundry_result(), github_result()
    first, second = collection_job(foundry, ARTIFACT), collection_job(github, WORKSPACE)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def collect(job):
        barrier.wait()
        return foundry if job == first else github

    def request(method, url, token, body, condition):
        with lock:
            return blobs.request(method, url, token, body, condition)

    outcomes = run_collection_batch(
        jobs=(first, second),
        collect=collect,
        storage_for=lambda _: access,
        max_workers=2,
        artifact_request=request,
        checkpoint_request=request,
    )
    assert [outcome.job for outcome in outcomes] == [first, second]
    assert [outcome.status for outcome in outcomes] == ["complete", "complete"]
    assert blobs.versions == 6


def test_collection_runner_exposes_ambiguous_marker_write():
    blobs = Blobs()
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def lost_marker(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        if method == "PUT" and "/initializations/" in url:
            raise PublicationOutcomeUnknown("unknown")
        return response

    outcome = run_collection_batch(
        jobs=(job,),
        collect=lambda _: result,
        storage_for=lambda _: access,
        artifact_request=lost_marker,
        checkpoint_request=blobs.request,
    )[0]
    assert outcome.status == "reconciliation_required"
    assert outcome.checkpoint is None
    assert not any("/checkpoints/" in url for url in blobs.blobs)


def test_collection_runner_requires_reconciliation_for_read_failure_after_marker():
    blobs = Blobs()
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )
    reads = 0

    def checkpoint_request(method, url, token, body, condition):
        nonlocal reads
        if method == "GET":
            reads += 1
            if reads == 2:
                raise PublicationError("unavailable")
        return blobs.request(method, url, token, body, condition)

    outcome = run_collection_batch(
        jobs=(job,),
        collect=lambda _: result,
        storage_for=lambda _: access,
        artifact_request=blobs.request,
        checkpoint_request=checkpoint_request,
    )[0]
    assert outcome.status == "reconciliation_required"
    assert any("/initializations/" in url for url in blobs.blobs)
    assert not any("/checkpoints/" in url for url in blobs.blobs)


def test_collection_runner_distinguishes_prewrite_failures_and_advances():
    blobs = Blobs()
    result = foundry_result()
    first = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )
    arguments = {
        "storage_for": lambda _: access,
        "artifact_request": blobs.request,
        "checkpoint_request": blobs.request,
    }
    no_init = replace(first, initialize=False)
    assert (
        run_collection_batch(jobs=(no_init,), collect=lambda _: result, **arguments)[0].status
        == "not_found"
    )
    assert blobs.versions == 0
    assert (
        run_collection_batch(jobs=(first,), collect=lambda _: result, **arguments)[0].status
        == "complete"
    )

    start = START + timedelta(days=1)
    later = replace(
        result,
        start=start,
        end=start + timedelta(days=1),
        rows=(dict(result.rows[0], TimeGenerated=start.isoformat()),),
    )
    next_job = replace(collection_job(later, TENANT), initialize=False)
    assert (
        run_collection_batch(jobs=(next_job,), collect=lambda _: later, **arguments)[0].status
        == "complete"
    )
    assert blobs.versions == 5

    start += timedelta(days=2)
    gap = replace(
        result,
        start=start,
        end=start + timedelta(days=1),
        rows=(dict(result.rows[0], TimeGenerated=start.isoformat()),),
    )
    gap_job = replace(collection_job(gap, WORKSPACE), initialize=False)
    assert (
        run_collection_batch(jobs=(gap_job,), collect=lambda _: gap, **arguments)[0].status
        == "rejected"
    )
    assert blobs.versions == 5

    def failed_read(method, url, token, body, condition):
        raise PublicationError("unavailable")

    arguments["checkpoint_request"] = failed_read
    assert (
        run_collection_batch(jobs=(gap_job,), collect=lambda _: gap, **arguments)[0].status
        == "failed"
    )


def test_collection_runner_surfaces_unexpected_errors_with_other_outcomes():
    blobs = Blobs()
    foundry, github = foundry_result(), github_result()
    first, second = collection_job(foundry, ARTIFACT), collection_job(github, WORKSPACE)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def collect(job):
        if job == first:
            raise KeyError("private diagnostic detail")
        return github

    with pytest.raises(CollectionBatchError) as error:
        run_collection_batch(
            jobs=(first, second),
            collect=collect,
            storage_for=lambda _: access,
            artifact_request=blobs.request,
            checkpoint_request=blobs.request,
        )
    assert [outcome.status for outcome in error.value.outcomes] == ["complete"]
    assert error.value.outcomes[0].job == second
    assert error.value.failures[0].job == first
    assert error.value.failures[0].error_type == "KeyError"
    assert not error.value.failures[0].write_attempted
    assert "private diagnostic detail" not in str(error.value)


def test_collection_runner_reports_unexpected_error_after_write():
    blobs = Blobs()
    result = foundry_result()
    job = collection_job(result, ARTIFACT)
    access = StorageAccess(
        OPTIONS["evidence"], "evidence-token", OPTIONS["checkpoints"], "checkpoint-token"
    )

    def fail_after_write(method, url, token, body, condition):
        response = blobs.request(method, url, token, body, condition)
        if method == "PUT":
            raise RuntimeError("private transport detail")
        return response

    with pytest.raises(CollectionBatchError) as error:
        run_collection_batch(
            jobs=(job,),
            collect=lambda _: result,
            storage_for=lambda _: access,
            artifact_request=fail_after_write,
            checkpoint_request=blobs.request,
        )
    assert error.value.failures[0].error_type == "RuntimeError"
    assert error.value.failures[0].write_attempted
    assert len(blobs.blobs) == 1
