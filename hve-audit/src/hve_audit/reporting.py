"""Organization-scoped governance dashboards and non-personal KPIs."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from typing import Any

from hve_audit.models import SecurityFinding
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
    finops_data: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if view not in VIEWS:
        raise ValueError(f"unsupported report view: {view}")
    registrations = store.list_registrations(tenant=tenant)
    reports = store.list_validation_reports(tenant=tenant)
    snapshots = [
        snapshot
        for registration in registrations
        for snapshot in store.list_snapshots(
            tenant=tenant,
            repository=registration.repository,
        )
    ]
    latest_snapshot = {}
    for snapshot in snapshots:
        prior = latest_snapshot.get(snapshot.source.repository.casefold())
        if prior is None or snapshot.generated_at > prior.generated_at:
            latest_snapshot[snapshot.source.repository.casefold()] = snapshot
    latest_report = {}
    for report in reports:
        prior = latest_report.get(report.repository.casefold())
        if prior is None or report.checked_at > prior.checked_at:
            latest_report[report.repository.casefold()] = report

    repositories = []
    exceptions = []
    for registration in registrations:
        repository = registration.repository.casefold()
        latest = latest_snapshot.get(repository)
        validation = latest_report.get(repository)
        if (
            latest is not None
            and validation is not None
            and validation.snapshot_id != latest.snapshot_id
        ):
            validation = None
        repo_exceptions = store.list_exceptions(tenant=tenant, repository=repository)
        exceptions.extend(repo_exceptions)
        repositories.append(
            {
                "repository": registration.repository,
                "enabled": registration.enabled,
                "policy_drift": registration.policy_drift,
                "has_evidence": latest is not None,
                "latest_snapshot": latest.snapshot_id if latest else None,
                "latest_archive_at": latest.generated_at.isoformat() if latest else None,
                "latest_validation_valid": validation.valid if validation else None,
                "latest_validation_at": validation.checked_at.isoformat() if validation else None,
                "active_exceptions": sum(
                    1 for record in repo_exceptions if record.expires_at > datetime.now(UTC)
                ),
                "storage_bytes": store.storage_bytes(tenant=tenant, repository=repository),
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
    open_findings = [
        finding for finding in findings if finding.state == "open" and finding.severity != "unknown"
    ]
    now = datetime.now(UTC)
    total_repositories = len(registrations)
    evidenced = sum(1 for item in repositories if item["has_evidence"])
    valid_latest = sum(1 for item in repositories if item["latest_validation_valid"] is True)
    active_exceptions = sum(1 for record in exceptions if record.expires_at > now)

    if view == "security":
        data: dict[str, Any] = {
            "findings_total": len(findings),
            "open_findings": len(open_findings),
            "open_by_severity": dict(Counter(item.severity for item in open_findings)),
            "unavailable_sources": sum(1 for item in findings if item.state == "unavailable"),
            "findings": [
                _finding_summary(finding)
                for finding in findings
                if finding.state in {"open", "unavailable"}
            ],
        }
    elif view == "compliance":
        data = {
            "repositories_governed": total_repositories,
            "latest_validations_passed": valid_latest,
            "active_exceptions": active_exceptions,
            "expired_exceptions": sum(1 for record in exceptions if record.expires_at <= now),
            "protected_snapshots": sum(1 for item in snapshots if item.protected),
            "critical_snapshots_with_approvals": sum(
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
            ),
        }
    elif view == "operations":
        data = {
            "incomplete_operations": len(operations),
            "failed_operations": sum(1 for item in operations if item.state == "failed"),
            "running_or_pending_operations": sum(
                1 for item in operations if item.state in {"running", "pending"}
            ),
            "policy_drift_repositories": sum(1 for item in registrations if item.policy_drift),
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
            "total_bytes": sum(item["storage_bytes"] for item in repositories),
            "repositories": [
                {"repository": item["repository"], "bytes": item["storage_bytes"]}
                for item in repositories
            ],
        }
    elif view == "finops":
        data = (
            {
                "status": "available",
                "source": "GitHub Copilot metrics API",
                "cost": "unavailable from this API",
                "usage": summarize_copilot_metrics(finops_data),
            }
            if finops_data is not None
            else {
                "status": "unavailable",
                "reason": (
                    "Copilot usage integration is disabled or no authorized metrics were returned"
                ),
            }
        )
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
            ]
        }
    elif view == "engineering":
        data = {"repositories": repositories}
    elif view == "coverage":
        data = {
            "repository_coverage": evidenced / total_repositories if total_repositories else 0.0,
            "validation_coverage": valid_latest / total_repositories if total_repositories else 0.0,
            "repositories_governed": total_repositories,
            "repositories_with_evidence": evidenced,
            "repositories_with_passing_validation": valid_latest,
            "repositories": repositories,
        }
    else:
        data = {
            "repositories_governed": total_repositories,
            "evidence_coverage": evidenced / total_repositories if total_repositories else 0.0,
            "latest_validation_coverage": valid_latest / total_repositories
            if total_repositories
            else 0.0,
            "active_exceptions": active_exceptions,
            "open_security_findings": len(open_findings),
            "archival_failures": sum(1 for item in operations if item.state == "failed"),
        }
    return {
        "view": view,
        "tenant": tenant,
        "generated_at": now.isoformat(),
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


def summarize_copilot_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    numeric_fields = (
        "total_active_users",
        "total_engaged_users",
        "total_code_suggestions",
        "total_code_acceptances",
        "total_code_lines_suggested",
        "total_code_lines_accepted",
    )
    totals = {
        field: sum(
            value
            for record in records
            if isinstance((value := record.get(field)), int) and not isinstance(value, bool)
        )
        for field in numeric_fields
    }
    return {
        "days_reported": len(records),
        "aggregate_counts": totals,
        "contains_individual_user_data": False,
    }
