"""Evidence-to-code freshness and governance validation."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hve_audit.git import GitError, GitRepository
from hve_audit.models import (
    ApprovalRecord,
    ArtifactKind,
    EffectivePolicy,
    EvidenceSnapshot,
    ExceptionRecord,
    ValidationFinding,
    ValidationReport,
)
from hve_audit.security import EvidenceSecurityError, sanitize_text
from hve_audit.storage import LocalArchive, StoreError

_DOCUMENTATION_ONLY = (
    "docs/",
    "documentation/",
    ".copilot-tracking/",
    ".hve-tracking/",
)
_SECURITY_PATH_MARKERS = ("auth", "security", "secret", "credential", "identity", "permission")
_INFRA_PATH_MARKERS = ("infra/", "infrastructure/", "terraform", "bicep", ".tf")
_DEPENDENCY_FILES = {
    "package.json",
    "package-lock.json",
    "pyproject.toml",
    "uv.lock",
    "go.mod",
    "go.sum",
    "cargo.toml",
    "cargo.lock",
    "requirements.txt",
}


def _has_evidence_content(path: str, content: bytes) -> bool:
    try:
        text = content.decode("utf-8").strip()
    except UnicodeDecodeError:
        return False
    if not text:
        return False
    suffix = Path(path).suffix.casefold()
    if suffix == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return False
        return isinstance(data, (dict, list)) and bool(data)
    if suffix == ".md":
        text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        return any(
            re.search(r"\w", line, flags=re.UNICODE)
            for line in text.splitlines()
            if not re.match(r"^\s{0,3}#{1,6}(?:\s|$)", line)
        )
    return True


def conditional_requirements(
    policy: EffectivePolicy, snapshot: EvidenceSnapshot
) -> set[ArtifactKind]:
    changed = [path.casefold().replace("\\", "/") for path in snapshot.change.changed_files]
    required: set[ArtifactKind] = set()
    for kind in policy.conditional_artifacts:
        if (
            (
                kind == ArtifactKind.TESTS
                and any(
                    not path.startswith(_DOCUMENTATION_ONLY)
                    and not path.endswith((".md", ".rst", ".txt"))
                    for path in changed
                )
            )
            or (
                kind == ArtifactKind.RESEARCH
                and any(
                    path.rsplit("/", 1)[-1] in _DEPENDENCY_FILES or "new-technology" in path
                    for path in changed
                )
            )
            or (
                kind == ArtifactKind.ARCHITECTURE
                and any(marker in path for marker in _INFRA_PATH_MARKERS for path in changed)
            )
            or (
                kind == ArtifactKind.SECURITY
                and (
                    policy.criticality in {"high", "critical"}
                    or any(marker in path for marker in _SECURITY_PATH_MARKERS for path in changed)
                    or any(
                        label.casefold() in {"security", "production"}
                        for label in snapshot.change.labels
                    )
                )
            )
        ):
            required.add(kind)
    return required


def _valid_exception(
    exception: ExceptionRecord | None,
    snapshot: EvidenceSnapshot,
    policy: EffectivePolicy,
    now: datetime,
) -> bool:
    if exception is None:
        return False
    return (
        exception.repository.casefold() == snapshot.source.repository.casefold()
        and exception.pull_request_number == snapshot.change.pull_request_number
        and exception.approved_at <= now
        and exception.expires_at > now
        and exception.expires_at
        <= exception.approved_at + timedelta(days=policy.exception_max_days)
        and exception.approved_by.casefold()
        in {person.casefold() for person in policy.exception_approvers}
        and exception.artifact_sha256 is not None
        and exception.artifact_sha256 == snapshot.metadata.get("exception_request_sha256")
        and any(
            artifact.path
            in {
                ".copilot-tracking/exception-request.json",
                ".hve-tracking/exception-request.json",
            }
            and artifact.sha256 == exception.artifact_sha256
            for artifact in snapshot.artifacts
        )
        and exception.approved_commit_sha is not None
        and exception.approved_tree_hash == snapshot.metadata.get("source_tree_hash")
        and exception.github_review_id is not None
        and (
            not exception.follow_up_required
            or (
                exception.follow_up_due is not None
                and exception.follow_up_due > exception.approved_at
                and exception.follow_up_due > now
                and exception.follow_up_due <= exception.expires_at
            )
        )
    )


def _authorized_approval(
    approval: ApprovalRecord,
    policy: EffectivePolicy,
    allowed_roles: set[str],
) -> bool:
    allowed_approvers = policy.approval_roles.get(approval.role, set())
    return approval.role in allowed_roles and approval.approver.casefold() in {
        person.casefold() for person in allowed_approvers
    }


def validate_snapshot(
    snapshot: EvidenceSnapshot,
    policy: EffectivePolicy,
    repository: GitRepository,
    store: LocalArchive,
    *,
    expected_repository: str,
    exception: ExceptionRecord | None = None,
    approvals: list[ApprovalRecord] | None = None,
    source_revision: str | None = None,
    now: datetime | None = None,
) -> ValidationReport:
    checked_at = now or datetime.now(UTC)
    exception = exception or snapshot.exception
    findings: list[ValidationFinding] = []

    def add(code: str, message: str, severity: str = "error", artifact: str | None = None) -> None:
        findings.append(
            ValidationFinding(
                code=code,
                message=message,
                severity=severity,  # type: ignore[arg-type]
                artifact_path=artifact,
            )
        )

    if store.is_remote_imported_snapshot(snapshot.snapshot_id):
        add(
            "snapshot_unverified_origin",
            "remotely imported evidence is historical and cannot authorize validation",
        )

    try:
        if source_revision is None:
            final_head = repository.commit_sha()
            tree_hash = repository.source_tree_hash()
        else:
            final_head = repository.commit_sha(source_revision)
            tree_hash = repository.source_tree_hash(source_revision)
    except GitError as exc:
        add("git_metadata_unavailable", str(exc))
        final_head = snapshot.change.final_head_sha
        tree_hash = snapshot.metadata.get("source_tree_hash", "0" * 64)

    if snapshot.source.repository.casefold() != expected_repository.casefold():
        add("repository_mismatch", "snapshot repository does not match the requested repository")
    if not policy.enabled:
        add("policy_disabled", "governance policy is disabled for this repository")

    recorded_tree_hash = snapshot.metadata.get("source_tree_hash")
    if not recorded_tree_hash:
        add("tree_hash_missing", "snapshot does not record an application source-tree hash")
    elif recorded_tree_hash != tree_hash:
        add(
            "source_tree_changed",
            "application code differs from the code represented by the evidence snapshot",
        )
    elif snapshot.change.final_head_sha != final_head:
        add(
            "tracking_cleanup_only",
            "commit SHA changed but the application source tree is unchanged",
            "warning",
        )

    actual_changed: set[str] | None = None
    if snapshot.change.base_sha:
        try:
            actual_changed = set(
                repository.changed_files(snapshot.change.base_sha)
                if source_revision is None
                else repository.changed_files(snapshot.change.base_sha, source_revision)
            )
        except GitError as exc:
            add("changed_files_unavailable", str(exc))
    else:
        add(
            "base_sha_missing",
            "changed-file reconciliation could not run because the base SHA is absent",
            "warning",
        )
        if snapshot.change.pull_request_number is not None:
            add(
                "base_sha_required",
                "pull-request snapshots require a base SHA for policy and changed-file validation",
            )
    if actual_changed is not None:
        recorded_changed = set(snapshot.change.changed_files)
        if actual_changed != recorded_changed:
            add(
                "changed_files_mismatch",
                "recorded implementation files do not match the final pull-request diff",
            )

    all_approval_records = approvals if approvals is not None else snapshot.approvals
    latest_review_by_approver: dict[str, tuple[datetime, int]] = {}
    for approval in all_approval_records:
        if approval.review_state == "commented":
            continue
        key = approval.approver.casefold()
        revision = (approval.approved_at, approval.github_review_id or -1)
        if key not in latest_review_by_approver or revision > latest_review_by_approver[key]:
            latest_review_by_approver[key] = revision
    approval_records = [
        approval
        for approval in all_approval_records
        if approval.review_state != "commented"
        if (approval.approved_at, approval.github_review_id or -1)
        == latest_review_by_approver[approval.approver.casefold()]
    ]
    bound_hashes = {artifact.sha256 for artifact in snapshot.artifacts} | {tree_hash}
    valid_approval_records = [
        approval
        for approval in approval_records
        if approval.review_state == "approved"
        and _authorized_approval(approval, policy, {"pr_reviewer"})
        and approval.pull_request_number == snapshot.change.pull_request_number
        and approval.artifact_sha256 in bound_hashes
        and (
            approval.source_commit_sha == snapshot.change.final_head_sha
            or approval.artifact_sha256 == snapshot.metadata.get("source_tree_hash")
        )
    ]
    changed_evidence: set[str] | None = None
    if snapshot.change.pull_request_number is not None and snapshot.change.base_sha:
        try:
            changed_evidence = set(
                repository.changed_files(
                    snapshot.change.base_sha,
                    snapshot.source.commit_sha,
                    include_tracking=True,
                )
            )
        except GitError as exc:
            add("evidence_changes_unavailable", str(exc))
            changed_evidence = set()

    present: set[ArtifactKind] = set()
    eligible_plan_hashes: set[str] = set()
    for artifact in snapshot.artifacts:
        try:
            content = store.get_object(artifact.sha256)
        except StoreError:
            add(
                "artifact_integrity",
                "evidence artifact is missing or failed its SHA-256 check",
                artifact=artifact.path,
            )
            continue
        if not _has_evidence_content(artifact.path, content):
            continue
        if snapshot.change.pull_request_number is not None:
            if changed_evidence is None or artifact.path not in changed_evidence:
                continue
            try:
                committed = repository.file_content(snapshot.source.commit_sha, artifact.path)
                sanitized, _ = sanitize_text(committed.decode("utf-8"))
            except (GitError, UnicodeDecodeError, EvidenceSecurityError):
                add(
                    "evidence_commit_unavailable",
                    "evidence could not be verified against the committed pull-request head",
                    artifact=artifact.path,
                )
                continue
            if sanitized.encode("utf-8").replace(b"\r\n", b"\n") != content.replace(
                b"\r\n", b"\n"
            ):
                add(
                    "evidence_commit_mismatch",
                    "evidence does not match the committed pull-request head",
                    artifact=artifact.path,
                )
                continue
        present.add(artifact.kind)
        if artifact.kind == ArtifactKind.PLAN:
            eligible_plan_hashes.add(artifact.sha256)
    present.discard(ArtifactKind.APPROVAL)
    if valid_approval_records:
        present.add(ArtifactKind.APPROVAL)

    required = set(policy.required_artifacts) | conditional_requirements(policy, snapshot)
    if snapshot.change.work_item_ids:
        required.discard(ArtifactKind.WORK_ITEM)
    missing = required - present

    valid_exception = _valid_exception(exception, snapshot, policy, checked_at)
    if snapshot.metadata.get("exception_request_sha256") and exception is None:
        add(
            "exception_approval_missing",
            "exception request has no authorized approval for the final pull-request head",
        )
    if exception is not None and not valid_exception:
        add(
            "exception_invalid",
            "exception is expired, unauthorized, or does not match this pull request",
        )
    if missing and not valid_exception:
        for kind in sorted(missing, key=lambda item: item.value):
            add("evidence_missing", f"required evidence is missing: {kind.value}")
    elif missing:
        add(
            "exception_applied",
            "an authorized exception waived missing evidence; follow-up remains auditable",
            "warning",
        )

    if policy.approved_hve_versions and snapshot.hve_version not in policy.approved_hve_versions:
        add("hve_version_unapproved", "snapshot HVE version is absent or not approved")

    if ArtifactKind.REVIEW in required:
        reviewed_sha = snapshot.change.reviewed_commit_sha
        reviewed_tree = snapshot.metadata.get("reviewed_tree_hash")
        if not reviewed_sha:
            add("review_sha_missing", "review evidence is not bound to a source commit")
        elif reviewed_sha != final_head and reviewed_tree != tree_hash:
            add("review_stale", "application code changed after the recorded review")
        elif reviewed_sha != final_head:
            add(
                "reviewed_tree_unchanged",
                "review commit differs but the application source tree is unchanged",
                "warning",
            )

    if ArtifactKind.TESTS in required:
        test_sha = snapshot.change.test_execution_sha
        test_tree = snapshot.metadata.get("test_tree_hash")
        if not test_sha:
            add("test_sha_missing", "test evidence is not bound to a source commit")
        elif test_sha != final_head and test_tree != tree_hash:
            add(
                "tests_stale", "test results do not correspond to the final application source tree"
            )
        elif test_sha != final_head:
            add(
                "test_tree_unchanged",
                "test commit differs but the application source tree is unchanged",
                "warning",
            )

    if policy.require_human_pr_approval:
        recorded_approvals = [
            approval
            for approval in valid_approval_records
            if approval.source_commit_sha == final_head or approval.artifact_sha256 == tree_hash
        ]
        if not recorded_approvals:
            add(
                "human_approval_missing",
                "no approved human review is bound to the final pull-request head",
            )
    if policy.profile.value == "critical":
        plan_approval = any(
            approval.review_state == "approved"
            and _authorized_approval(approval, policy, {"technical_lead", "architect"})
            and approval.pull_request_number == snapshot.change.pull_request_number
            and approval.artifact_sha256 in eligible_plan_hashes
            for approval in approval_records
        )
        if not plan_approval:
            add(
                "plan_approval_missing",
                "critical changes require an authorized technical-lead or architect approval "
                "bound to the implementation plan hash",
            )

    allowed_approval_hashes = {artifact.sha256 for artifact in snapshot.artifacts} | {
        snapshot.metadata.get("source_tree_hash", "")
    }
    for approval in all_approval_records:
        if approval.artifact_sha256 not in allowed_approval_hashes:
            add(
                "approval_hash_unmatched",
                "approval references an artifact absent from this snapshot",
                "warning",
            )

    return ValidationReport(
        repository=snapshot.source.repository,
        snapshot_id=snapshot.snapshot_id,
        checked_at=checked_at,
        final_head_sha=final_head,
        source_tree_hash=tree_hash,
        valid=not any(finding.severity == "error" for finding in findings),
        findings=findings,
        required_artifacts=required,
        present_artifacts=present,
    )
