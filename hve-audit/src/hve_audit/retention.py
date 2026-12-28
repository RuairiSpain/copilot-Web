"""Retention preview and explicitly confirmed local/remote pruning."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import EffectivePolicy, EvidenceSnapshot
from hve_audit.storage import LocalArchive, StoreError


@dataclass(frozen=True)
class RetentionPlan:
    repository: str
    tenant: str | None
    snapshot_ids: tuple[str, ...]
    protected_snapshot_ids: tuple[str, ...]
    expired_at: datetime
    delete_repository: bool = False


def _retention_days(settings: object, category: str) -> int:
    category_field = f"{category}_days"
    category_set = category_field in getattr(settings, "model_fields_set", set())
    if category_set:
        return int(getattr(settings, category_field))
    if "days" in getattr(settings, "model_fields_set", set()):
        return int(settings.days)
    return int(getattr(settings, category_field))


def plan_local_prune(
    store: LocalArchive,
    policy: EffectivePolicy,
    *,
    tenant: str,
    repository: str,
    now: datetime | None = None,
) -> RetentionPlan:
    candidates = store.retention_candidates(
        policy,
        now=now,
        tenant=tenant,
        repository=repository,
    )
    snapshots = store.list_snapshots(tenant=tenant, repository=repository)
    candidate_ids = {snapshot.snapshot_id for snapshot in candidates}
    protected = tuple(
        sorted(
            snapshot.snapshot_id
            for snapshot in snapshots
            if snapshot.snapshot_id not in candidate_ids
        )
    )
    return RetentionPlan(
        repository=repository,
        tenant=tenant,
        snapshot_ids=tuple(sorted(candidate_ids)),
        protected_snapshot_ids=protected,
        expired_at=now or datetime.now(UTC),
    )


def apply_local_prune(
    store: LocalArchive,
    plan: RetentionPlan,
    *,
    apply: bool,
) -> dict[str, int | bool]:
    if not apply:
        return {"applied": False, "snapshots_deleted": 0, "objects_deleted": 0}
    if plan.tenant is None:
        raise ValueError("local retention plan is missing tenant scope")
    deleted = store.delete_snapshots(
        plan.snapshot_ids,
        tenant=plan.tenant,
        repository=plan.repository,
    )
    objects_deleted = store.garbage_collect()
    return {"applied": True, "snapshots_deleted": deleted, "objects_deleted": objects_deleted}


def plan_remote_partition_prune(
    client: GitHubClient,
    audit_repository: str,
    policy: EffectivePolicy,
    *,
    source_repository: str | None = None,
    now: datetime | None = None,
) -> RetentionPlan:
    _, name = client._slug(audit_repository)
    partition_start, partition_end = _partition_range(name)
    current = now or datetime.now(UTC)
    entries = client.list_content_entries(audit_repository, "snapshots")
    if len(entries) >= 1000:
        raise StoreError("remote snapshot directory listing may be truncated; refusing retention")
    manifests: list[EvidenceSnapshot] = []
    for entry in entries:
        path = entry.get("path")
        if entry.get("type") != "file" or not isinstance(path, str) or not path.endswith(".json"):
            continue
        content = client.get_content(audit_repository, path)
        try:
            data = json.loads(content)
            manifests.append(EvidenceSnapshot.model_validate(data))
        except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as exc:
            raise StoreError(
                "remote snapshot manifest failed validation; refusing retention"
            ) from exc
    if not manifests:
        raise StoreError("remote repository contains no verifiable evidence snapshots")
    if any(not partition_start <= snapshot.generated_at < partition_end for snapshot in manifests):
        raise StoreError("snapshot timestamps do not match the repository partition")

    expired: list[str] = []
    protected: list[str] = []
    source_repos: set[str] = set()
    current_pull_requests: dict[str, set[int]] = {}
    for snapshot in manifests:
        source_repos.add(snapshot.source.repository)
        if (
            source_repository
            and snapshot.source.repository.casefold() != source_repository.casefold()
        ):
            raise StoreError(
                "remote snapshot source does not match the requested source repository"
            )
        if snapshot.protected or (snapshot.active and policy.retention.protect_active):
            protected.append(snapshot.snapshot_id)
            continue
        retention_days = _retention_days(policy.retention, snapshot.category)
        if snapshot.generated_at + timedelta(days=retention_days) <= current:
            expired.append(snapshot.snapshot_id)
        else:
            protected.append(snapshot.snapshot_id)
        if snapshot.change.pull_request_number:
            current_pull_requests.setdefault(snapshot.source.repository, set()).add(
                snapshot.change.pull_request_number
            )

    if len(source_repos) != 1:
        raise StoreError("partition contains evidence from multiple source repositories")
    for source_repo, pull_numbers in current_pull_requests.items():
        try:
            open_numbers = {
                int(item["number"])
                for item in client.list_open_pull_requests(source_repo)
                if item.get("number") is not None
            }
        except GitHubError as exc:
            raise StoreError(
                f"cannot verify active pull requests for {source_repo} (HTTP {exc.status})"
            ) from exc
        if open_numbers.intersection(pull_numbers):
            protected.extend(
                snapshot.snapshot_id
                for snapshot in manifests
                if snapshot.source.repository == source_repo
                and snapshot.change.pull_request_number in open_numbers
            )
    protected_set = set(protected)
    expired = [snapshot_id for snapshot_id in expired if snapshot_id not in protected_set]
    return RetentionPlan(
        repository=audit_repository,
        tenant=None,
        snapshot_ids=tuple(sorted(expired)),
        protected_snapshot_ids=tuple(sorted(protected_set)),
        expired_at=partition_end,
        delete_repository=bool(expired) and len(expired) == len(manifests),
    )


def apply_remote_partition_prune(
    client: GitHubClient,
    plan: RetentionPlan,
    *,
    apply: bool,
    confirm_repository: str | None,
) -> dict[str, str | bool]:
    if not plan.delete_repository:
        return {
            "applied": False,
            "deleted": False,
            "reason": "partition is not wholly expired or contains protected evidence",
        }
    if not apply:
        return {"applied": False, "deleted": False, "reason": "preview only"}
    if confirm_repository is None or confirm_repository.casefold() != plan.repository.casefold():
        raise ValueError("remote prune requires --confirm-repository matching the full owner/name")
    client.delete_private_repository(plan.repository, confirm_repository=confirm_repository)
    return {"applied": True, "deleted": True, "repository": plan.repository}


def _partition_range(name: str) -> tuple[datetime, datetime]:
    monthly = re.fullmatch(r".+-hve-audit-(\d{4})-(\d{2})", name)
    annual = re.fullmatch(r".+-hve-audit-(\d{4})", name)
    if monthly:
        year, month = (int(value) for value in monthly.groups())
        if not 1 <= month <= 12:
            raise StoreError("audit repository partition month is invalid")
        start = datetime(year, month, 1, tzinfo=UTC)
        if month == 12:
            return start, datetime(year + 1, 1, 1, tzinfo=UTC)
        return start, datetime(year, month + 1, 1, tzinfo=UTC)
    if annual:
        year = int(annual.group(1))
        return datetime(year, 1, 1, tzinfo=UTC), datetime(year + 1, 1, 1, tzinfo=UTC)
    raise StoreError("remote retention only supports monthly or annual HVE Audit partitions")
