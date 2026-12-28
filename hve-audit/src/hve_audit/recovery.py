"""Reconcile local object-store state and retry idempotent remote archives."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from hve_audit.archive import finish_operation, push_snapshot
from hve_audit.git import GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import (
    EffectivePolicy,
    EvidenceSnapshot,
    OperationRecord,
)
from hve_audit.security import SanitizedFile
from hve_audit.storage import LocalArchive, StoreError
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
            snapshot_policy = policy_resolver(snapshot)
            stored_approvals = (
                store.list_approvals(
                    tenant=tenant,
                    repository=repository,
                    pull_request_number=snapshot.change.pull_request_number,
                )
                if snapshot.change.pull_request_number is not None
                else []
            )
            approvals_by_key = {
                (
                    ("github", approval.github_review_id, approval.role.casefold())
                    if approval.github_review_id is not None
                    else (
                        "local",
                        approval.approver.casefold(),
                        approval.role,
                        approval.approved_at,
                    )
                ): approval
                for approval in (*snapshot.approvals, *stored_approvals)
            }
            approvals = sorted(
                approvals_by_key.values(),
                key=lambda approval: (
                    approval.approved_at,
                    approval.approver.casefold(),
                    approval.role,
                    approval.github_review_id or 0,
                ),
            )
            if approvals != snapshot.approvals:
                files = [
                    SanitizedFile(
                        path=artifact.path,
                        content=store.get_object(artifact.sha256),
                        sha256=artifact.sha256,
                        redactions=(),
                    )
                    for artifact in snapshot.artifacts
                ]
                snapshot = store.archive(
                    tenant=tenant,
                    source=snapshot.source,
                    change=snapshot.change,
                    files=files,
                    hve_version=snapshot.hve_version,
                    approvals=approvals,
                    exception=snapshot.exception,
                    category=snapshot.category,
                    active=snapshot.active,
                    protected=snapshot.protected,
                    metadata=snapshot.metadata,
                )
            report = validate_snapshot(
                snapshot,
                snapshot_policy,
                GitRepository(root),
                store,
                expected_repository=repository,
                approvals=approvals or None,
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
                audit_repository=(
                    registration.audit_repository if registration is not None else None
                ),
            )
        except (GitHubError, StoreError) as exc:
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
