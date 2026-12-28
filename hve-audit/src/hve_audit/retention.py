"""Retention preview and explicitly confirmed local/remote pruning."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import EffectivePolicy, EvidenceSnapshot, RetentionSettings
from hve_audit.security import scan_for_secrets
from hve_audit.storage import LocalArchive, StoreError


@dataclass(frozen=True)
class RetentionPlan:
    repository: str
    tenant: str | None
    snapshot_ids: tuple[str, ...]
    protected_snapshot_ids: tuple[str, ...]
    expired_at: datetime
    delete_repository: bool = False
    protect_active: bool = True
    policy: EffectivePolicy | None = None
    source_repository: str | None = None
    manifest_hashes: tuple[tuple[str, str], ...] = ()
    empty_partition: bool = False


def _retention_days(settings: RetentionSettings, category: str) -> int:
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
    open_pull_request_numbers: set[int] | None = None,
) -> RetentionPlan:
    candidates = store.retention_candidates(
        policy,
        now=now,
        tenant=tenant,
        repository=repository,
    )
    snapshots = store.list_snapshots(tenant=tenant, repository=repository)
    candidate_ids = {snapshot.snapshot_id for snapshot in candidates}
    for snapshot in snapshots:
        pull_number = snapshot.change.pull_request_number
        if pull_number is not None and (
            open_pull_request_numbers is None or pull_number in open_pull_request_numbers
        ):
            candidate_ids.discard(snapshot.snapshot_id)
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
        protect_active=policy.retention.protect_active,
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
        protect_active=plan.protect_active,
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
    repository_info = client.verify_private_audit_repository(audit_repository)
    description = str(repository_info.get("description", ""))
    if source_repository and (
        description.casefold() != f"Private HVE Audit evidence for {source_repository}".casefold()
    ):
        raise StoreError(
            "audit repository description does not match the requested source repository"
        )
    try:
        entries = client.list_content_entries(audit_repository, "snapshots")
    except GitHubError as exc:
        if exc.status != 404:
            raise
        default_branch = repository_info.get("default_branch")
        if not isinstance(default_branch, str) or not default_branch:
            raise StoreError(
                "remote audit repository is uninitialized; refusing to treat it as empty"
            ) from exc
        client.list_content_entries(audit_repository, "", ref=default_branch)
        entries = []
    if len(entries) >= 1000:
        raise StoreError("remote snapshot directory listing may be truncated; refusing retention")
    manifests: list[EvidenceSnapshot] = []
    seen_snapshot_ids: set[str] = set()
    manifest_hashes: list[tuple[str, str]] = []
    for entry in entries:
        path = entry.get("path")
        if entry.get("type") != "file" or not isinstance(path, str) or not path.endswith(".json"):
            continue
        content = client.get_content(audit_repository, path)
        try:
            data = json.loads(content)
            snapshot = EvidenceSnapshot.model_validate(data)
        except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as exc:
            raise StoreError(
                "remote snapshot manifest failed validation; refusing retention"
            ) from exc
        if (
            path != f"snapshots/{snapshot.snapshot_id}.json"
            or snapshot.snapshot_id in seen_snapshot_ids
        ):
            raise StoreError(
                "remote snapshot path or identifier is inconsistent; refusing retention"
            )
        seen_snapshot_ids.add(snapshot.snapshot_id)
        manifests.append(snapshot)
        manifest_hashes.append((path, hashlib.sha256(content).hexdigest()))
    if not manifests:
        return RetentionPlan(
            repository=audit_repository,
            tenant=None,
            snapshot_ids=(),
            protected_snapshot_ids=(),
            expired_at=partition_end,
            policy=policy,
            source_repository=source_repository,
            manifest_hashes=(),
            empty_partition=True,
        )
    if any(not partition_start <= snapshot.generated_at < partition_end for snapshot in manifests):
        raise StoreError("snapshot timestamps do not match the repository partition")
    source_repos = {snapshot.source.repository for snapshot in manifests}
    if len(source_repos) != 1:
        raise StoreError("partition contains evidence from multiple source repositories")
    if source_repository and any(
        source.casefold() != source_repository.casefold() for source in source_repos
    ):
        raise StoreError("remote snapshot source does not match the requested source repository")

    expired: list[str] = []
    protected: list[str] = []
    current_pull_requests: dict[str, set[int]] = {}
    for snapshot in manifests:
        if snapshot.change.pull_request_number:
            current_pull_requests.setdefault(snapshot.source.repository, set()).add(
                snapshot.change.pull_request_number
            )

    pull_request_states: dict[tuple[str, int], tuple[str, bool]] = {}
    for source_repo, pull_numbers in current_pull_requests.items():
        for pull_number in pull_numbers:
            try:
                pull_request = client.get_pull_request(source_repo, pull_number)
            except GitHubError as exc:
                raise StoreError(
                    f"cannot verify pull request {source_repo}#{pull_number} "
                    f"(HTTP {exc.status}); refusing retention"
                ) from exc
            if pull_request.get("number") != pull_number:
                raise StoreError("pull request identity is inconsistent; refusing retention")
            state = pull_request.get("state")
            merged = pull_request.get("merged")
            if (
                state not in {"open", "closed"}
                or not isinstance(merged, bool)
                or (state == "open" and merged)
            ):
                raise StoreError("pull request status is incomplete; refusing retention")
            pull_request_states[(source_repo.casefold(), pull_number)] = (state, merged)

    for snapshot in manifests:
        if snapshot.protected or (snapshot.active and policy.retention.protect_active):
            protected.append(snapshot.snapshot_id)
            continue
        retention_category = snapshot.category
        snapshot_pull_number = snapshot.change.pull_request_number
        if snapshot_pull_number is not None:
            state, merged = pull_request_states[
                (snapshot.source.repository.casefold(), snapshot_pull_number)
            ]
            if state == "open":
                protected.append(snapshot.snapshot_id)
                continue
            if merged and snapshot.category == "unmerged":
                retention_category = "merged"
        retention_days = _retention_days(policy.retention, retention_category)
        if snapshot.generated_at + timedelta(days=retention_days) <= current:
            expired.append(snapshot.snapshot_id)
        else:
            protected.append(snapshot.snapshot_id)

    protected_set = set(protected)
    expired = [snapshot_id for snapshot_id in expired if snapshot_id not in protected_set]
    return RetentionPlan(
        repository=audit_repository,
        tenant=None,
        snapshot_ids=tuple(sorted(expired)),
        protected_snapshot_ids=tuple(sorted(protected_set)),
        expired_at=partition_end,
        delete_repository=bool(expired) and len(expired) == len(manifests),
        policy=policy,
        source_repository=source_repository,
        manifest_hashes=tuple(sorted(manifest_hashes)),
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
    if plan.policy is None:
        raise ValueError("remote retention plan is missing its policy context")
    current = plan_remote_partition_prune(
        client,
        plan.repository,
        plan.policy,
        source_repository=plan.source_repository,
    )
    if (
        not current.delete_repository
        or current.snapshot_ids != plan.snapshot_ids
        or current.manifest_hashes != plan.manifest_hashes
    ):
        return {
            "applied": False,
            "deleted": False,
            "reason": "partition changed or is no longer wholly eligible; create a new preview",
        }
    client.delete_private_repository(plan.repository, confirm_repository=confirm_repository)
    return {"applied": True, "deleted": True, "repository": plan.repository}


def set_remote_snapshot_protection(
    client: GitHubClient,
    audit_repository: str,
    snapshot_id: str,
    *,
    protected: bool,
    source_repository: str | None = None,
) -> EvidenceSnapshot:
    if not re.fullmatch(r"[a-f0-9]{24}", snapshot_id):
        raise ValueError("snapshot id must be 24 lowercase hexadecimal characters")
    client.verify_private_audit_repository(audit_repository)
    ref = client.branch_head(audit_repository)
    path = f"snapshots/{snapshot_id}.json"
    content = client.get_content(audit_repository, path, ref=ref)
    try:
        snapshot = EvidenceSnapshot.model_validate_json(content)
    except (ValidationError, ValueError) as exc:
        raise StoreError("remote snapshot manifest failed validation") from exc
    if snapshot.snapshot_id != snapshot_id:
        raise StoreError("remote snapshot id does not match its manifest path")
    if source_repository and snapshot.source.repository.casefold() != source_repository.casefold():
        raise StoreError("remote snapshot source does not match the requested source repository")
    if snapshot.protected == protected:
        return snapshot
    updated = EvidenceSnapshot.model_validate(
        {**snapshot.model_dump(mode="python"), "protected": protected}
    )
    manifest = json.dumps(
        updated.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    scan_for_secrets([manifest])
    commit = client.commit_files(
        audit_repository,
        {path: manifest},
        f"{'Protect' if protected else 'Unprotect'} HVE evidence snapshot {snapshot_id}",
        expected_parent=ref,
    )
    try:
        persisted = EvidenceSnapshot.model_validate_json(
            client.get_content(audit_repository, path, ref=commit)
        )
    except (ValidationError, ValueError) as exc:
        raise StoreError("updated remote snapshot manifest failed validation") from exc
    if persisted.snapshot_id != snapshot_id or persisted.protected != protected:
        raise StoreError("remote snapshot protection update was not persisted")
    return persisted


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
