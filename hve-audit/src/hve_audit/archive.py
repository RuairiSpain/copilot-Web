"""Evidence collection and idempotent local/GitHub snapshot archival."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from hve_audit.git import GitError, GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import (
    ApprovalRecord,
    EffectivePolicy,
    EvidenceChange,
    EvidenceSnapshot,
    EvidenceSource,
    ExceptionRecord,
    OperationRecord,
    RepositoryRegistration,
)
from hve_audit.provenance import collect_declared_github_provenance, collect_declared_hve_provenance
from hve_audit.security import (
    EvidenceSecurityError,
    SanitizedFile,
    collect_files,
    sanitize_text,
    scan_for_secrets,
)
from hve_audit.storage import LocalArchive, StoreError, immutable_snapshot_data
from hve_audit.traceability import collect_approvals, collect_exception_approval
from hve_audit.validation import validate_snapshot


@dataclass(frozen=True)
class ArchiveResult:
    snapshot: EvidenceSnapshot
    validation: dict[str, object]
    audit_repository: str | None = None
    remote_commit_sha: str | None = None


def audit_repository_name(source_repository: str, created_at: datetime, partition: str) -> str:
    owner, name = source_repository.split("/", 1)
    if partition == "monthly":
        suffix = created_at.strftime("-%Y-%m")
    elif partition == "annual":
        suffix = created_at.strftime("-%Y")
    else:
        suffix = ""
    normalized = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).lstrip(".-")
    marker = "-hve-audit"
    available = 100 - len(suffix) - len(marker)
    base = normalized
    if len(base) > available:
        discriminator = hashlib.sha256(source_repository.casefold().encode()).hexdigest()[:10]
        base = f"{base[: available - len(discriminator) - 1]}-{discriminator}"
    return f"{owner}/{base}{marker}{suffix}"


def snapshot_audit_repository(
    snapshot: EvidenceSnapshot, partition: str, registration: RepositoryRegistration | None
) -> str:
    if partition == "none" and registration is not None and registration.audit_repository:
        return registration.audit_repository
    return audit_repository_name(snapshot.source.repository, snapshot.generated_at, partition)


def create_snapshot(
    *,
    root: Path,
    tenant: str,
    repository_name: str,
    policy: EffectivePolicy,
    store: LocalArchive,
    pull_request_number: int | None = None,
    base_sha: str | None = None,
    reviewed_commit_sha: str | None = None,
    test_execution_sha: str | None = None,
    work_item_ids: list[str] | None = None,
    labels: list[str] | None = None,
    work_item_type: str | None = None,
    production_impact: bool = False,
    hve_version: str | None = None,
    approvals: list[ApprovalRecord] | None = None,
    exception: ExceptionRecord | None = None,
    github_client: GitHubClient | None = None,
    pull_request_author: object = None,
    merge_commit_sha: str | None = None,
    merged_at: datetime | None = None,
    category: str = "unmerged",
    active: bool = False,
    protected: bool = False,
) -> tuple[EvidenceSnapshot, dict[str, object]]:
    for field_name, values in (
        ("work item id", work_item_ids or []),
        ("pull request label", labels or []),
        ("work item type", [work_item_type] if work_item_type else []),
    ):
        for value in values:
            sanitized, findings = sanitize_text(value)
            if findings or sanitized != value:
                raise EvidenceSecurityError(f"{field_name} contains sensitive data")
    if hve_version:
        sanitized_version, findings = sanitize_text(hve_version)
        if findings or sanitized_version != hve_version:
            raise EvidenceSecurityError("HVE version contains sensitive data")
    for approval in approvals or []:
        for value in (approval.approver, approval.role):
            sanitized_value, findings = sanitize_text(value)
            if findings or sanitized_value != value:
                raise EvidenceSecurityError("approval metadata contains sensitive data")

    repository = GitRepository(root)
    exception_request_path: str | None = None
    commit_sha = repository.commit_sha()
    tree_sha = repository.tree_sha()
    source_tree_hash = repository.source_tree_hash()
    changed = repository.changed_files(base_sha) if base_sha else []
    files = collect_files(root, policy.artifact_paths)
    pr_commits: list[dict[str, object]] = []
    if github_client is not None and pull_request_number is not None:
        exception_paths = {
            ".copilot-tracking/exception-request.json",
            ".hve-tracking/exception-request.json",
        }
        changed_exception_paths = (
            set(repository.changed_files(base_sha, include_tracking=True)) & exception_paths
            if base_sha
            else set()
        )
        try:
            list_files = getattr(github_client, "list_pull_request_files", None)
            pr_files = (
                list_files(repository_name, pull_request_number) if callable(list_files) else []
            )
            changed_exception_paths.update(
                str(item.get("filename"))
                for item in pr_files
                if isinstance(item, dict) and str(item.get("filename")) in exception_paths
            )
            list_commits = getattr(github_client, "list_pull_request_commits", None)
            if callable(list_commits):
                pr_commits = list_commits(repository_name, pull_request_number)
                for commit_data in pr_commits:
                    for item in commit_data.get("files", []):
                        if isinstance(item, dict) and str(item.get("filename")) in exception_paths:
                            changed_exception_paths.add(str(item["filename"]))
        except (GitHubError, ValueError):
            raise EvidenceSecurityError(
                "cannot verify exception request history for the pull request"
            ) from None
        request_files = []
        for path in sorted(exception_paths):
            try:
                content = repository.file_content(commit_sha, path)
            except GitError:
                continue
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise EvidenceSecurityError("exception request must be UTF-8 JSON") from exc
            safe_content, redactions = sanitize_text(text)
            if redactions or safe_content.encode("utf-8") != content:
                raise EvidenceSecurityError("exception request contains sensitive data")
            request_files.append(
                SanitizedFile(
                    path=path,
                    content=content,
                    sha256=hashlib.sha256(content).hexdigest(),
                    redactions=(),
                )
            )
        if len(request_files) > 1 or len(changed_exception_paths) > 1:
            raise EvidenceSecurityError("only one HVE Audit exception request may be used")
        if changed_exception_paths:
            exception_request_path = next(iter(changed_exception_paths))
        files = [item for item in files if item.path not in exception_paths] + request_files
        approvals = collect_approvals(
            github_client,
            repository,
            repository_name=repository_name,
            pull_request_number=pull_request_number,
            final_head_sha=commit_sha,
            source_tree_hash=source_tree_hash,
            files=[(item.path, item.sha256) for item in files],
            policy=policy,
            review_cutoff=merged_at,
        )
        exception_files = [item for item in request_files if item.path in exception_paths]
        if exception_files and exception_files[0].redactions:
            raise EvidenceSecurityError("exception request contains sensitive data")
        (
            exception_request_sha256,
            collected_exception,
            reviewed_exception_file,
        ) = collect_exception_approval(
            github_client,
            git_repository=repository,
            repository=repository_name,
            pull_request_number=pull_request_number,
            final_head_sha=commit_sha,
            policy=policy,
            request_content=exception_files[0].content if exception_files else None,
            changed_request_paths=changed_exception_paths,
            base_sha=base_sha,
            allow_merged=category == "merged" and merge_commit_sha is not None,
            now=merged_at,
        )
        if collected_exception is not None and reviewed_exception_file is not None:
            files = [item for item in files if item.path != reviewed_exception_file.path]
            files.append(reviewed_exception_file)
        if exception is None:
            exception = collected_exception
    else:
        exception_request_sha256 = exception.artifact_sha256 if exception else None
    review_tree_hash = (
        repository.source_tree_hash(reviewed_commit_sha) if reviewed_commit_sha else ""
    )
    test_tree_hash = repository.source_tree_hash(test_execution_sha) if test_execution_sha else ""
    provenance = collect_declared_hve_provenance(
        repository, files, commit_sha=commit_sha, base_sha=base_sha
    )
    github_provenance = collect_declared_github_provenance(
        pr_commits, final_head_sha=commit_sha, pull_request_author=pull_request_author
    )
    source = EvidenceSource(
        repository=repository_name,
        commit_sha=commit_sha,
        tree_sha=tree_sha,
    )
    change = EvidenceChange(
        pull_request_number=pull_request_number,
        base_sha=base_sha,
        final_head_sha=commit_sha,
        reviewed_commit_sha=reviewed_commit_sha,
        test_execution_sha=test_execution_sha,
        work_item_ids=work_item_ids or [],
        changed_files=changed,
        labels=labels or [],
        work_item_type=work_item_type,
        production_impact=production_impact,
    )
    snapshot = store.archive(
        tenant=tenant,
        source=source,
        change=change,
        files=files,
        hve_version=hve_version,
        approvals=approvals or [],
        category=category,
        active=active,
        protected=protected,
        metadata={
            "profile": policy.profile.value,
            "source_tree_hash": source_tree_hash,
            "reviewed_tree_hash": review_tree_hash,
            "test_tree_hash": test_tree_hash,
            **({"hve_rpi_provenance": provenance} if provenance is not None else {}),
            **({"github_ai_provenance": github_provenance} if github_provenance else {}),
            **({"merge_commit_sha": merge_commit_sha} if merge_commit_sha else {}),
            **({"merged_at": merged_at.isoformat()} if merged_at else {}),
            **(
                {"exception_request_sha256": exception_request_sha256}
                if exception_request_sha256
                else {}
            ),
            **(
                {"exception_request_path": exception_request_path}
                if exception_request_sha256 and exception_request_path
                else {}
            ),
        },
        exception=exception,
    )
    # Live GitHub reviews supersede the local cache, including when there are none.
    approval_records = (
        store.list_approvals(
            tenant=tenant,
            repository=repository_name,
            pull_request_number=pull_request_number,
        )
        if pull_request_number is not None and github_client is None
        else []
    )
    report = validate_snapshot(
        snapshot,
        policy,
        repository,
        store,
        expected_repository=repository_name,
        exception=exception,
        approvals=approval_records or None,
    )
    store.save_validation_report(report, tenant=tenant)
    if exception is not None:
        store.save_exception(exception, tenant=tenant)
    return snapshot, report.model_dump(mode="json")


def push_snapshot(
    snapshot: EvidenceSnapshot,
    store: LocalArchive,
    client: GitHubClient,
    *,
    partition: str,
    audit_repository: str | None = None,
    provision: bool = True,
) -> tuple[str, str]:
    audit_repo = audit_repository or audit_repository_name(
        snapshot.source.repository, snapshot.generated_at, partition
    )
    artifact_files: dict[str, bytes] = {}
    for artifact in snapshot.artifacts:
        content = store.get_object(artifact.sha256)
        if hashlib.sha256(content).hexdigest() != artifact.sha256:
            raise StoreError("artifact integrity changed before remote archive")
        object_path = f"objects/sha256/{artifact.sha256[:2]}/{artifact.sha256}"
        artifact_files[object_path] = content
    manifest_path = f"snapshots/{snapshot.snapshot_id}.json"
    manifest = json.dumps(
        snapshot.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    reports = [
        report
        for report in store.list_validation_reports(
            tenant=snapshot.source.repository.split("/", 1)[0],
            repository=snapshot.source.repository,
        )
        if report.snapshot_id == snapshot.snapshot_id
    ]
    report_files: dict[str, bytes] = {}
    for report in reports:
        if (
            report.final_head_sha != snapshot.source.commit_sha
            or report.source_tree_hash != snapshot.metadata.get("source_tree_hash")
        ):
            raise StoreError("validation report does not match the snapshot")
        report_data = report.model_dump(mode="json")
        for field in ("required_artifacts", "present_artifacts"):
            report_data[field] = sorted(report_data[field])
        content = json.dumps(
            report_data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        digest = hashlib.sha256(content).hexdigest()
        report_files[f"validation-reports/{snapshot.snapshot_id}/{digest}.json"] = content
    scan_for_secrets([manifest, *artifact_files.values(), *report_files.values()])
    description = f"Private HVE Audit evidence for {snapshot.source.repository}"
    if provision:
        client.ensure_private_repository(audit_repo, description)
    else:
        details = client.verify_private_audit_repository(audit_repo)
        if str(details.get("description", "")).casefold() != description.casefold():
            raise StoreError("audit repository does not belong to the source repository")
    ref = client.branch_head(audit_repo)
    manifest_exists = False
    try:
        existing = client.get_content(audit_repo, manifest_path, ref=ref)
    except GitHubError as exc:
        if exc.status != 404:
            raise
    else:
        try:
            existing_snapshot = EvidenceSnapshot.model_validate_json(existing)
        except (ValidationError, ValueError) as exc:
            raise StoreError("existing remote snapshot manifest is invalid") from exc
        if existing_snapshot.snapshot_id != snapshot.snapshot_id:
            raise StoreError("remote snapshot id already exists with different content")
        existing_immutable = immutable_snapshot_data(existing_snapshot)
        current_immutable = immutable_snapshot_data(snapshot)
        if existing_immutable != current_immutable:
            raise StoreError("remote snapshot id already exists with conflicting evidence")
        manifest_exists = True

    files: dict[str, bytes] = {}
    for path, content in {**artifact_files, **report_files}.items():
        try:
            remote_content = client.get_content(audit_repo, path, ref=ref)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            files[path] = content
        else:
            expected_digest = path.rsplit("/", 1)[-1].removesuffix(".json")
            if hashlib.sha256(remote_content).hexdigest() != expected_digest:
                kind = "evidence object" if path.startswith("objects/") else "validation report"
                raise StoreError(f"remote {kind} failed its SHA-256 integrity check")
    if not manifest_exists:
        files[manifest_path] = manifest
    if not files:
        return audit_repo, "already-archived"
    commit_sha = client.commit_files(
        audit_repo,
        files,
        f"Archive HVE evidence snapshot {snapshot.snapshot_id}",
        expected_parent=ref,
    )
    return audit_repo, commit_sha


def start_operation(
    store: LocalArchive,
    *,
    tenant: str,
    repository: str,
    operation: str,
    audit_repository: str | None = None,
) -> OperationRecord:
    now = datetime.now(UTC)
    record = OperationRecord(
        operation_id=uuid.uuid4().hex[:24],
        operation=operation,
        tenant=tenant,
        repository=repository,
        started_at=now,
        state="running",
        attempts=1,
        audit_repository=audit_repository,
    )
    store.record_operation(record)
    return record


def finish_operation(
    store: LocalArchive,
    operation: OperationRecord,
    *,
    state: Literal["pending", "running", "failed", "completed"],
    snapshot_id: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    audit_repository: str | None = None,
) -> OperationRecord:
    updated = OperationRecord.model_validate(
        {
            **operation.model_dump(mode="python"),
            "completed_at": datetime.now(UTC),
            "state": state,
            "snapshot_id": snapshot_id,
            "error_code": error_code,
            "error_message": error_message,
            "audit_repository": audit_repository or operation.audit_repository,
        }
    )
    store.record_operation(updated)
    return updated
