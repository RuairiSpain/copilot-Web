"""Reconcile local object-store state and retry idempotent remote archives."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from hve_audit.archive import finish_operation, push_snapshot, snapshot_audit_repository
from hve_audit.git import GitError, GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import (
    EffectivePolicy,
    EvidenceSnapshot,
    OperationRecord,
)
from hve_audit.security import SanitizedFile
from hve_audit.storage import LocalArchive, StoreError
from hve_audit.traceability import collect_approvals, collect_exception_approval
from hve_audit.validation import validate_snapshot


def reconcile_local(
    store: LocalArchive, *, tenant: str, repository: str
) -> dict[str, int | list[str]]:
    snapshots = store.list_snapshots(tenant=tenant, repository=repository)
    missing: list[str] = []
    corrupt: list[str] = []
    for snapshot in snapshots:
        for artifact in snapshot.artifacts:
            try:
                store.get_object(artifact.sha256)
            except StoreError:
                missing.append(f"{snapshot.snapshot_id}:{artifact.path}")
                corrupt.append(snapshot.snapshot_id)
    removed_orphans = store.garbage_collect()
    incomplete = store.incomplete_operations(tenant=tenant, repository=repository)
    return {
        "snapshots_checked": len(snapshots),
        "missing_or_corrupt_artifacts": sorted(set(missing)),
        "affected_snapshots": sorted(set(corrupt)),
        "orphan_objects_removed": removed_orphans,
        "incomplete_operations": len(incomplete),
    }


def retry_remote_archives(
    store: LocalArchive,
    client: GitHubClient,
    *,
    tenant: str,
    repository: str,
    partition: str,
    root: Path,
    policy_resolver: Callable[[EvidenceSnapshot], EffectivePolicy],
) -> dict[str, int | list[str]]:
    completed: list[str] = []
    failed: list[str] = []
    blocked: list[str] = []
    operations = store.incomplete_operations(tenant=tenant, repository=repository)
    registration = next(
        (
            item
            for item in store.list_registrations(tenant=tenant)
            if item.repository.casefold() == repository.casefold()
        ),
        None,
    )
    for operation in operations:
        if operation.operation != "archive" or not operation.snapshot_id:
            continue
        if registration is not None and not registration.enabled:
            store.record_operation(
                OperationRecord.model_validate(
                    {
                        **operation.model_dump(mode="python"),
                        "completed_at": datetime.now(UTC),
                        "state": "failed",
                        "attempts": operation.attempts + 1,
                        "error_code": "repository_offboarded",
                        "error_message": (
                            "remote archive retry blocked because repository is offboarded"
                        ),
                    }
                )
            )
            blocked.append(operation.operation_id)
            continue
        try:
            snapshot = store.get_snapshot(
                operation.snapshot_id,
                tenant=tenant,
                repository=repository,
            )
            git_repository = GitRepository(root)
            source_revision = snapshot.source.commit_sha
            merged_at = None
            if snapshot.change.pull_request_number is not None:
                pull_request = client.get_pull_request(
                    repository, snapshot.change.pull_request_number
                )
                if (
                    pull_request.get("state") not in {"open", "closed"}
                    or (pull_request.get("head") or {}).get("sha") != source_revision
                    or not isinstance(pull_request.get("merged"), bool)
                    or (
                        snapshot.category == "merged"
                        and (
                            pull_request.get("state") != "closed"
                            or pull_request.get("merged") is not True
                            or pull_request.get("merge_commit_sha")
                            != snapshot.metadata.get("merge_commit_sha")
                        )
                    )
                ):
                    raise StoreError(
                        "pull request is unavailable or no longer matches the pending snapshot"
                    )
                if pull_request.get("merged") is True:
                    try:
                        current = pull_request.get("merged_at")
                        if not isinstance(current, str):
                            raise ValueError("missing merge timestamp")
                        merged_at = datetime.fromisoformat(current.replace("Z", "+00:00"))
                        if merged_at.utcoffset() is None or merged_at > datetime.now(UTC):
                            raise ValueError("inconsistent merge timestamp")
                        if snapshot.category == "merged":
                            recorded = snapshot.metadata["merged_at"]
                            recorded_merged_at = datetime.fromisoformat(
                                recorded.replace("Z", "+00:00")
                            )
                            if (
                                recorded_merged_at.utcoffset() is None
                                or recorded_merged_at != merged_at
                            ):
                                raise ValueError("inconsistent merge timestamp")
                    except (KeyError, ValueError) as exc:
                        raise StoreError("pending snapshot merge timestamp is invalid") from exc
                git_repository.fetch_pull_request_head(
                    snapshot.change.pull_request_number,
                    source_revision,
                )
            snapshot_policy = policy_resolver(snapshot)
            if snapshot.change.pull_request_number is not None:
                approvals = collect_approvals(
                    client,
                    git_repository,
                    repository_name=repository,
                    pull_request_number=snapshot.change.pull_request_number,
                    final_head_sha=source_revision,
                    source_tree_hash=snapshot.metadata.get("source_tree_hash", ""),
                    files=[(item.path, item.sha256) for item in snapshot.artifacts],
                    policy=snapshot_policy,
                    review_cutoff=merged_at,
                )
            else:
                approvals = snapshot.approvals
            exception = snapshot.exception
            files = [
                SanitizedFile(
                    path=artifact.path,
                    content=store.get_object(artifact.sha256),
                    sha256=artifact.sha256,
                    redactions=(),
                )
                for artifact in snapshot.artifacts
            ]
            exception_path = snapshot.metadata.get("exception_request_path")
            exception_hash = snapshot.metadata.get("exception_request_sha256")
            if (
                exception_hash
                and exception_path
                and snapshot.change.pull_request_number is not None
                and snapshot.change.base_sha is not None
            ):
                request_file = next((item for item in files if item.path == exception_path), None)
                if request_file is not None:
                    request_hash, exception, reviewed_request = collect_exception_approval(
                        client,
                        git_repository=git_repository,
                        repository=repository,
                        pull_request_number=snapshot.change.pull_request_number,
                        final_head_sha=source_revision,
                        policy=snapshot_policy,
                        request_content=request_file.content,
                        changed_request_paths={exception_path},
                        base_sha=snapshot.change.base_sha,
                        allow_merged=snapshot.category == "merged"
                        and bool(snapshot.metadata.get("merge_commit_sha")),
                        now=merged_at,
                    )
                    if request_hash != exception_hash:
                        exception = None
                    if reviewed_request is not None:
                        files = [item for item in files if item.path != exception_path]
                        files.append(reviewed_request)
            if approvals != snapshot.approvals or exception != snapshot.exception or files:
                updated_snapshot = store.archive(
                    tenant=tenant,
                    source=snapshot.source,
                    change=snapshot.change,
                    files=files,
                    hve_version=snapshot.hve_version,
                    approvals=approvals,
                    exception=exception,
                    category=snapshot.category,
                    active=snapshot.active,
                    protected=snapshot.protected,
                    metadata=snapshot.metadata,
                )
                snapshot = updated_snapshot
            report = validate_snapshot(
                snapshot,
                snapshot_policy,
                git_repository,
                store,
                expected_repository=repository,
                approvals=approvals or None,
                source_revision=source_revision,
            )
            store.save_validation_report(report, tenant=tenant)
            if not report.valid:
                blocked.append(operation.operation_id)
                updated = OperationRecord.model_validate(
                    {
                        **operation.model_dump(mode="python"),
                        "completed_at": datetime.now(UTC),
                        "state": "failed",
                        "attempts": operation.attempts + 1,
                        "snapshot_id": snapshot.snapshot_id,
                        "error_code": "evidence_validation_failed",
                        "error_message": "current evidence validation failed; remote push blocked",
                    }
                )
                store.record_operation(updated)
                continue
            push_snapshot(
                snapshot,
                store,
                client,
                partition=partition,
                audit_repository=operation.audit_repository
                or snapshot_audit_repository(snapshot, partition, registration),
                provision=snapshot.category != "merged",
            )
        except (GitHubError, GitError, StoreError, ValueError) as exc:
            failed.append(operation.operation_id)
            updated = OperationRecord.model_validate(
                {
                    **operation.model_dump(mode="python"),
                    "completed_at": datetime.now(UTC),
                    "state": "failed",
                    "attempts": operation.attempts + 1,
                    "error_code": getattr(exc, "code", "archive_retry_failed"),
                    "error_message": str(exc),
                }
            )
            store.record_operation(updated)
            continue
        attempted = OperationRecord.model_validate(
            {
                **operation.model_dump(mode="python"),
                "attempts": operation.attempts + 1,
            }
        )
        finish_operation(
            store,
            attempted,
            state="completed",
            snapshot_id=snapshot.snapshot_id,
        )
        completed.append(operation.operation_id)
    return {
        "completed_operations": completed,
        "failed_operations": failed,
        "blocked_operations": blocked,
    }
