"""Run bounded independent collection jobs against externally protected storage."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from .cloud_checkpoint import CloudCheckpoint, _validated_snapshot
from .cloud_ingestion import (
    CloudCheckpointUncertain,
    CloudEvidenceUncertain,
    CloudInitializationUncertain,
    CloudStore,
    _artifact_request,
    store_cloud_snapshot,
)
from .ledger import Snapshot, Source
from .publication import (
    PublicationConflict,
    PublicationError,
    PublicationNotFound,
    PublicationOutcomeUnknown,
    Transport,
    _request,
)
from .sources import foundry_checkpoint, github_checkpoint, m365_checkpoint
from .sources.errors import (
    SourceDeniedError,
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from .sources.foundry_scopes import ScopeResult
from .sources.github_config import GitHubFeedResult
from .sources.m365_checkpoint import M365UserFeedResult

SourceResult = ScopeResult | GitHubFeedResult | M365UserFeedResult
JobStatus = Literal[
    "complete",
    "replayed",
    "denied",
    "incomplete",
    "failed",
    "invalid_result",
    "not_found",
    "rejected",
    "conflict",
    "reconciliation_required",
]


@dataclass(frozen=True)
class CollectionJob:
    source: Source
    partition_id: str
    start: datetime
    end: datetime
    artifact_id: str
    revision: int = 1
    initialize: bool = False


@dataclass(frozen=True)
class StorageAccess:
    evidence: CloudStore
    evidence_token: str = field(repr=False)
    checkpoints: CloudStore
    checkpoint_token: str = field(repr=False)


@dataclass(frozen=True)
class JobOutcome:
    job: CollectionJob
    status: JobStatus
    checkpoint: CloudCheckpoint | None = None
    retry_after: float | None = None


@dataclass(frozen=True)
class JobFailure:
    job: CollectionJob
    error_type: str
    write_attempted: bool


class CollectionBatchError(RuntimeError):
    """Unexpected errors occurred; completed outcomes remain available."""

    def __init__(self, outcomes: tuple[JobOutcome, ...], failures: tuple[JobFailure, ...]):
        super().__init__("one or more collection jobs raised unexpected exceptions")
        self.outcomes = outcomes
        self.failures = failures


@dataclass
class _RunState:
    job: CollectionJob
    write_attempted: bool = False


def _validate_jobs(jobs: Sequence[CollectionJob], max_workers: int) -> tuple[CollectionJob, ...]:
    if type(max_workers) is not int or not 1 <= max_workers <= 8:
        raise ValueError("max_workers must be an integer from 1 to 8")
    if len(jobs) > 1000:
        raise ValueError("batch exceeds 1000 jobs")
    validated = []
    partitions: set[tuple[str, str]] = set()
    artifacts: set[str] = set()
    for job in jobs:
        if not isinstance(job, CollectionJob):
            raise TypeError("jobs must contain CollectionJob values")
        if job.source not in ("foundry", "github", "m365"):
            raise ValueError("unsupported collection source")
        if type(job.initialize) is not bool:
            raise ValueError("initialize must be boolean")
        snapshot = _validated_snapshot(
            Snapshot(
                job.source, job.partition_id, job.start, job.end, job.revision, job.artifact_id, 0
            )
        )
        key = (snapshot.source, snapshot.partition_id)
        if key in partitions or snapshot.artifact_id in artifacts:
            raise ValueError("batch must use distinct partitions and artifact IDs")
        partitions.add(key)
        artifacts.add(snapshot.artifact_id)
        validated.append(
            CollectionJob(
                snapshot.source,
                snapshot.partition_id,
                snapshot.start,
                snapshot.end,
                snapshot.artifact_id,
                snapshot.revision,
                job.initialize,
            )
        )
    return tuple(validated)


def _matches_job(job: CollectionJob, result: SourceResult) -> bool:
    # Validate scope and window even for noncomplete results, without persisting rows.
    scoped = replace(result, status="complete", rows=()) if result.status != "complete" else result
    if isinstance(scoped, ScopeResult):
        snapshot = foundry_checkpoint._snapshot_for(
            foundry_checkpoint._validate_result(scoped), job.artifact_id, job.revision
        )
    elif isinstance(scoped, GitHubFeedResult):
        snapshot = github_checkpoint._snapshot_for(
            github_checkpoint._validate_result(scoped), job.artifact_id, job.revision
        )
    elif isinstance(scoped, M365UserFeedResult):
        snapshot = m365_checkpoint._snapshot_for(
            m365_checkpoint._validate_result(scoped), job.artifact_id, job.revision
        )
    else:
        raise TypeError("collector returned an unsupported source result")
    snapshot = _validated_snapshot(snapshot)
    return (snapshot.source, snapshot.partition_id, snapshot.start, snapshot.end) == (
        job.source,
        job.partition_id,
        job.start,
        job.end,
    )


def run_collection_batch(
    *,
    jobs: Sequence[CollectionJob],
    collect: Callable[[CollectionJob], SourceResult],
    storage_for: Callable[[CollectionJob], StorageAccess],
    max_workers: int = 1,
    artifact_request: Transport = _artifact_request,
    checkpoint_request: Transport = _request,
) -> tuple[JobOutcome, ...]:
    """Run one window per partition; independently enforce authorization and quotas.

    All configuration is checked before invoking callbacks. Callbacks run on
    worker threads and must be thread-safe when concurrency exceeds one. The
    collector must use the specified partition and window, enforce source
    permissions and opt-in policies, and not return partial rows. Unexpected
    exceptions are surfaced with the other job outcomes in CollectionBatchError.
    This is not a durable scheduler, distributed quota, immutable store, or
    approval boundary.
    """
    ordered = _validate_jobs(jobs, max_workers)

    def run(state: _RunState) -> JobOutcome:
        job = state.job
        try:
            result = collect(job)
        except (PermissionError, SourceDeniedError):
            return JobOutcome(job, "denied")
        except SourceIncompleteError:
            return JobOutcome(job, "incomplete")
        except SourceTransientError as exc:
            return JobOutcome(job, "failed", retry_after=exc.retry_after)
        except (SourceError, TimeoutError, ConnectionError):
            return JobOutcome(job, "failed")
        if not isinstance(result, (ScopeResult, GitHubFeedResult, M365UserFeedResult)):
            return JobOutcome(job, "invalid_result")
        if result.status not in ("complete", "denied", "incomplete", "failed"):
            return JobOutcome(job, "invalid_result")
        if result.status != "complete" and result.rows:
            return JobOutcome(job, "invalid_result")
        try:
            matches = _matches_job(job, result)
        except (ValueError, TypeError, AttributeError, OverflowError, SourceError):
            return JobOutcome(job, "invalid_result")
        if not matches:
            return JobOutcome(job, "invalid_result")
        if result.status != "complete":
            return JobOutcome(job, result.status, retry_after=result.retry_after)

        try:
            access = storage_for(job)
        except SourceTransientError as exc:
            return JobOutcome(job, "failed", retry_after=exc.retry_after)
        except (PermissionError, SourceError, TimeoutError, ConnectionError):
            return JobOutcome(job, "failed")
        if not isinstance(access, StorageAccess):
            return JobOutcome(job, "rejected")

        def marked(request: Transport) -> Transport:
            def send(method: str, url: str, token: str, body: bytes | None, condition: str | None):
                if method == "PUT":
                    state.write_attempted = True
                return request(method, url, token, body, condition)

            return send

        try:
            checkpoint, _, created = store_cloud_snapshot(
                result=result,
                artifact_id=job.artifact_id,
                revision=job.revision,
                evidence=access.evidence,
                evidence_token=access.evidence_token,
                checkpoints=access.checkpoints,
                checkpoint_token=access.checkpoint_token,
                expected_initial_start=job.start if job.initialize else None,
                artifact_request=marked(artifact_request),
                checkpoint_request=marked(checkpoint_request),
            )
        except (
            PublicationOutcomeUnknown,
            CloudInitializationUncertain,
            CloudCheckpointUncertain,
            CloudEvidenceUncertain,
        ):
            return JobOutcome(job, "reconciliation_required")
        except PublicationConflict:
            return JobOutcome(
                job, "reconciliation_required" if state.write_attempted else "conflict"
            )
        except PublicationNotFound:
            return JobOutcome(
                job, "reconciliation_required" if state.write_attempted else "not_found"
            )
        except PublicationError:
            return JobOutcome(job, "reconciliation_required" if state.write_attempted else "failed")
        except ValueError:
            return JobOutcome(
                job, "reconciliation_required" if state.write_attempted else "rejected"
            )
        return JobOutcome(job, "complete" if created else "replayed", checkpoint)

    states = tuple(_RunState(job) for job in ordered)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = tuple(pool.submit(run, state) for state in states)
        outcomes = []
        failures = []
        for state, future in zip(states, futures, strict=True):
            error = future.exception()
            if error is None:
                outcomes.append(future.result())
            elif isinstance(error, Exception):
                failures.append(JobFailure(state.job, type(error).__name__, state.write_attempted))
            else:
                raise error
    if failures:
        raise CollectionBatchError(tuple(outcomes), tuple(failures))
    return tuple(outcomes)
