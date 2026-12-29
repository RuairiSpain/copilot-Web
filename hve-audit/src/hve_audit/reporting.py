"""Organization-scoped governance dashboards and non-personal KPIs."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from hve_audit.models import EvidenceSnapshot, SecurityFinding, ValidationReport
from hve_audit.storage import LocalArchive

VIEWS = {
    "executive",
    "engineering",
    "security",
    "compliance",
    "operations",
    "storage",
    "finops",
    "audit",
    "coverage",
}

def build_report(
    store: LocalArchive,
    *,
    tenant: str,
    view: str,
) -> dict[str, Any]:
    if view not in VIEWS:
        raise ValueError(f"unsupported report view: {view}")
    registrations = store.list_registrations(tenant=tenant)
    reports = store.list_validation_reports(tenant=tenant)
    snapshots = store.list_snapshots(tenant=tenant)
    imported_repositories = store.imported_repositories(tenant=tenant)
    partial = bool(imported_repositories)
    registrations_by_repo = {item.repository.casefold(): item for item in registrations}
    latest_snapshot: dict[str, EvidenceSnapshot] = {}
    for snapshot in snapshots:
        prior = latest_snapshot.get(snapshot.source.repository.casefold())
        if prior is None or snapshot.generated_at > prior.generated_at:
            latest_snapshot[snapshot.source.repository.casefold()] = snapshot
    latest_report: dict[str, ValidationReport] = {}
    for report in reports:
        key = f"{report.repository.casefold()}:{report.snapshot_id}"
        prior_report = latest_report.get(key)
        if prior_report is None or report.checked_at > prior_report.checked_at:
            latest_report[key] = report

    repositories = []
    exceptions = []
    repository_names = {
        **{item.source.repository.casefold(): item.source.repository for item in snapshots},
        **{item.repository.casefold(): item.repository for item in registrations},
    }
    for repository, repository_name in sorted(repository_names.items()):
        registration = registrations_by_repo.get(repository)
        latest = latest_snapshot.get(repository)
        validation = (
            latest_report.get(f"{repository}:{latest.snapshot_id}") if latest is not None else None
        )
        repo_exceptions = store.list_exceptions(tenant=tenant, repository=repository)
        exceptions.extend(repo_exceptions)
        local_storage_bytes = store.storage_bytes(tenant=tenant, repository=repository)
        repositories.append(
            {
                "repository": repository_name,
                "enabled": registration.enabled if registration else None,
                "policy_drift": registration.policy_drift if registration else None,
                "has_evidence": latest is not None,
                "latest_snapshot": latest.snapshot_id if latest else None,
                "latest_archive_at": latest.generated_at.isoformat() if latest else None,
                "latest_validation_valid": validation.valid if validation else None,
                "latest_validation_at": validation.checked_at.isoformat() if validation else None,
                "known_active_exceptions": sum(
                    1 for record in repo_exceptions if record.expires_at > datetime.now(UTC)
                ),
                "active_exceptions": None
                if repository in imported_repositories
                else sum(1 for record in repo_exceptions if record.expires_at > datetime.now(UTC)),
                "storage_bytes": None
                if repository in imported_repositories
                else local_storage_bytes,
                "known_local_storage_bytes": local_storage_bytes,
            }
        )

    findings = store.list_findings(tenant=tenant)
    operations = [
        operation
        for registration in registrations
        for operation in store.incomplete_operations(
            tenant=tenant,
            repository=registration.repository,
        )
    ]
    open_findings = [finding for finding in findings if finding.state == "open"]
    now = datetime.now(UTC)
    total_repositories = len(registrations)
    evidenced = sum(
        1 for item in repositories if item["enabled"] is not None and item["has_evidence"]
    )
    valid_latest = sum(
        1
        for item in repositories
        if item["enabled"] is not None and item["latest_validation_valid"] is True
    )
    active_exceptions = sum(1 for record in exceptions if record.expires_at > now)
    protected_snapshots = sum(1 for item in snapshots if item.protected)
    critical_with_approvals = sum(
        1
        for item in snapshots
        if item.metadata.get("profile") == "critical"
        and item.change.pull_request_number is not None
        and any(
            approval.review_state == "approved"
            and approval.pull_request_number == item.change.pull_request_number
            and (
                approval.source_commit_sha == item.change.final_head_sha
                or approval.artifact_sha256
                in {artifact.sha256 for artifact in item.artifacts}
                | {item.metadata.get("source_tree_hash", "")}
            )
            for approval in item.approvals
        )
    )

    if view == "security":
        data: dict[str, Any] = {
            "findings_total": None if partial else len(findings),
            "open_findings": None if partial else len(open_findings),
            "open_by_severity": None
            if partial
            else dict(Counter(item.severity for item in open_findings)),
            "unavailable_sources": None
            if partial
            else sum(1 for item in findings if item.state == "unavailable"),
            "findings": [
                _finding_summary(finding)
                for finding in findings
                if finding.state in {"open", "unavailable"}
            ],
        }
    elif view == "compliance":
        data = {
            "repositories_governed": None if partial else total_repositories,
            "latest_validations_passed": None if partial else valid_latest,
            "active_exceptions": None if partial else active_exceptions,
            "known_active_exceptions": active_exceptions,
            "expired_exceptions": None
            if partial
            else sum(1 for record in exceptions if record.expires_at <= now),
            "protected_snapshots": None if partial else protected_snapshots,
            "known_protected_snapshots": protected_snapshots,
            "critical_snapshots_with_approvals": None if partial else critical_with_approvals,
            "known_critical_snapshots_with_approvals": critical_with_approvals,
        }
    elif view == "operations":
        data = {
            "incomplete_operations": None if partial else len(operations),
            "failed_operations": None if partial else sum(
                1 for item in operations if item.state == "failed"
            ),
            "running_or_pending_operations": None if partial else sum(
                1 for item in operations if item.state in {"running", "pending"}
            ),
            "policy_drift_repositories": None
            if partial
            else sum(1 for item in registrations if item.policy_drift),
            "operations": [
                {
                    "operation_id": item.operation_id,
                    "repository": item.repository,
                    "operation": item.operation,
                    "state": item.state,
                    "attempts": item.attempts,
                }
                for item in operations
            ],
        }
    elif view == "storage":
        data = {
            "total_bytes": None
            if partial
            else sum(item["known_local_storage_bytes"] for item in repositories),
            "known_local_object_bytes": sum(
                item["known_local_storage_bytes"] for item in repositories
            ),
            "repositories": [
                {
                    "repository": item["repository"],
                    "bytes": item["storage_bytes"],
                    "known_local_object_bytes": item["known_local_storage_bytes"],
                }
                for item in repositories
            ],
        }
    elif view == "finops":
        data = {
            "status": "unavailable",
            "reason": (
                "Live organization usage is not fetched by the local report; use the opt-in refresh"
            ),
        }
    elif view == "audit":
        data = {
            "snapshots": [
                {
                    "snapshot_id": item.snapshot_id,
                    "repository": item.source.repository,
                    "commit_sha": item.source.commit_sha,
                    "pull_request_number": item.change.pull_request_number,
                    "generated_at": item.generated_at.isoformat(),
                    "category": item.category,
                    "protected": item.protected,
                }
                for item in sorted(snapshots, key=lambda value: value.generated_at, reverse=True)
            ],
            "historical_validation_claims": store.list_historical_validation_claims(tenant=tenant),
        }
    elif view == "engineering":
        data = {"repositories": repositories}
    elif view == "coverage":
        data = {
            "repository_coverage": None
            if partial
            else evidenced / total_repositories if total_repositories else 0.0,
            "validation_coverage": None
            if partial
            else valid_latest / total_repositories if total_repositories else 0.0,
            "repositories_governed": None if partial else total_repositories,
            "repositories_with_evidence": None if partial else evidenced,
            "repositories_with_passing_validation": None if partial else valid_latest,
            "repositories": repositories,
        }
    else:
        data = {
            "repositories_governed": None if partial else total_repositories,
            "evidence_coverage": None
            if partial
            else evidenced / total_repositories if total_repositories else 0.0,
            "latest_validation_coverage": None
            if partial
            else valid_latest / total_repositories if total_repositories else 0.0,
            "active_exceptions": None if partial else active_exceptions,
            "open_security_findings": None if partial else len(open_findings),
            "archival_failures": None
            if partial
            else sum(1 for item in operations if item.state == "failed"),
        }
    return {
        "view": view,
        "tenant": tenant,
        "generated_at": now.isoformat(),
        "data_completeness": {
            "status": "partial" if partial else "local",
            "remote_import_repositories": sorted(imported_repositories),
            "note": (
                "Remote archives may omit registrations, validation reports, findings, and "
                "operations. Historical validation claims are unverified and excluded from totals."
                if partial
                else "Reports cover only records available in this local index."
            ),
        },
        "unregistered_repositories_with_evidence": sum(
            1 for item in repositories if item["enabled"] is None and item["has_evidence"]
        ),
        "data": data,
        "disclaimer": (
            "Aggregate governance metrics are not individual developer performance scores."
        ),
    }


def _finding_summary(finding: SecurityFinding) -> dict[str, str | None]:
    return {
        "repository": finding.repository,
        "finding_id": finding.finding_id,
        "source": finding.source,
        "severity": finding.severity,
        "state": finding.state,
        "title": finding.title,
        "url": finding.url,
    }
