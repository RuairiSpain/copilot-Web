"""GitHub-backed approvals, security findings, work items, tests, and releases."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from hve_audit.git import GitError, GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import (
    ApprovalRecord,
    EffectivePolicy,
    EvidenceSnapshot,
    ExceptionRecord,
    ExceptionRequest,
    SecurityFinding,
    TraceLink,
)
from hve_audit.security import (
    MAX_FILE_BYTES,
    EvidenceSecurityError,
    SanitizedFile,
    sanitize_text,
)
from hve_audit.storage import LocalArchive, artifact_kind_for_path


def _stable_id(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def collect_exception_approval(
    client: GitHubClient,
    *,
    git_repository: GitRepository,
    repository: str,
    pull_request_number: int,
    final_head_sha: str,
    policy: EffectivePolicy,
    request_content: bytes | None,
    changed_request_paths: set[str],
    base_sha: str | None,
    allow_merged: bool = False,
    now: datetime | None = None,
) -> tuple[str | None, ExceptionRecord | None, SanitizedFile | None]:
    """Bind a committed request to an authorized review of the final application tree."""
    checked_at = now or datetime.now(UTC)
    if not changed_request_paths:
        return None, None, None
    if request_content is not None:
        _parse_exception_request(request_content)
    allowed = {login.casefold() for login in policy.exception_approvers}
    if not allowed:
        return (
            hashlib.sha256(request_content).hexdigest() if request_content is not None else None,
            None,
            None,
        )

    pull_request = client.get_pull_request(repository, pull_request_number)
    is_open = pull_request.get("state") == "open" and pull_request.get("merged") is False
    is_merged = (
        allow_merged
        and pull_request.get("state") == "closed"
        and pull_request.get("merged") is True
    )
    if not (is_open or is_merged) or (pull_request.get("head") or {}).get("sha") != final_head_sha:
        return (
            hashlib.sha256(request_content).hexdigest() if request_content is not None else None,
            None,
            None,
        )

    final_tree_hash = git_repository.source_tree_hash(final_head_sha)
    review_history = client.list_reviews(repository, pull_request_number)
    latest_by_reviewer: dict[str, tuple[datetime, int, dict[str, Any]]] = {}
    for review in review_history:
        state = str(review.get("state", "")).casefold()
        if state == "commented":
            continue
        user = review.get("user") or {}
        login = user.get("login")
        submitted_at = review.get("submitted_at")
        review_id = review.get("id")
        if (
            not isinstance(login, str)
            or not isinstance(submitted_at, str)
            or not isinstance(review_id, (int, str))
        ):
            continue
        try:
            submitted = datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))
            identifier = int(review_id)
        except (TypeError, ValueError):
            continue
        if submitted.utcoffset() is None or submitted > checked_at:
            continue
        key = login.casefold()
        revision = (submitted, identifier, review)
        if key not in latest_by_reviewer or revision[:2] > latest_by_reviewer[key][:2]:
            latest_by_reviewer[key] = revision

    eligible: list[tuple[datetime, int, str, str, str, str, bytes]] = []
    latest_state = {
        login: str(review.get("state", "")).casefold()
        for login, (_, _, review) in latest_by_reviewer.items()
    }
    latest_revocation: dict[str, tuple[datetime, int]] = {}
    for review in review_history:
        state = str(review.get("state", "")).casefold()
        if state not in {"dismissed", "changes_requested"}:
            continue
        user = review.get("user") or {}
        login = str(user.get("login", "")).casefold()
        if not login:
            continue
        review_id = review.get("id")
        if not isinstance(review_id, (int, str)):
            continue
        try:
            submitted = datetime.fromisoformat(
                str(review.get("submitted_at")).replace("Z", "+00:00")
            )
            identifier = int(review_id)
        except (TypeError, ValueError):
            continue
        if submitted.utcoffset() is None or submitted > checked_at:
            continue
        if login not in latest_revocation or (submitted, identifier) > latest_revocation[login]:
            latest_revocation[login] = (submitted, identifier)
    for login in latest_by_reviewer:
        if login not in allowed or latest_state[login] in {"dismissed", "changes_requested"}:
            continue
        decisive_reviews = []
        for review in review_history:
            user = review.get("user") or {}
            if str(user.get("login", "")).casefold() != login:
                continue
            if str(review.get("state", "")).casefold() != "approved":
                continue
            submitted_at = review.get("submitted_at")
            review_id = review.get("id")
            if not isinstance(review_id, (int, str)):
                continue
            try:
                review_time = datetime.fromisoformat(str(submitted_at).replace("Z", "+00:00"))
                identifier = int(review_id)
            except (TypeError, ValueError):
                continue
            if review_time.utcoffset() is None or review_time > checked_at:
                continue
            revocation = latest_revocation.get(login)
            if revocation is not None and (review_time, identifier) <= revocation:
                continue
            commit_sha = review.get("commit_id")
            if not isinstance(commit_sha, str):
                continue
            try:
                reviewed_tree_hash = git_repository.source_tree_hash(commit_sha)
            except GitError:
                continue
            if reviewed_tree_hash != final_tree_hash:
                continue
            for path in sorted(changed_request_paths):
                try:
                    content = git_repository.file_content(commit_sha, path)
                except GitError:
                    continue
                if request_content is not None and content != request_content:
                    continue
                try:
                    request = _parse_exception_request(content)
                except ValueError:
                    continue
                if request is None:
                    continue
                if (
                    request.repository.casefold() != repository.casefold()
                    or request.pull_request_number != pull_request_number
                ):
                    continue
                decisive_reviews.append(
                    (
                        review_time,
                        identifier,
                        str(user["login"]),
                        commit_sha,
                        reviewed_tree_hash,
                        path,
                        content,
                    )
                )
        if decisive_reviews:
            eligible.extend(decisive_reviews)
    if not eligible:
        return (
            hashlib.sha256(request_content).hexdigest() if request_content is not None else None,
            None,
            None,
        )

    (
        approved_at,
        review_id,
        approver,
        approved_commit,
        approved_tree,
        request_path,
        approved_content,
    ) = max(eligible)
    request = _parse_exception_request(approved_content)
    if request is None:
        raise ValueError("reviewed exception request is empty")
    _validate_exception_request(request, policy, approved_at)
    if base_sha is None:
        raise ValueError("exception approval requires the pull-request base SHA")
    text = approved_content.decode("utf-8")
    sanitized, findings = sanitize_text(text)
    if findings or sanitized != text:
        raise ValueError("reviewed exception request contains sensitive data")
    artifact_content = sanitized.encode("utf-8")
    request_hash = hashlib.sha256(artifact_content).hexdigest()
    exception_id = _stable_id(
        repository.casefold(),
        str(pull_request_number),
        approved_commit,
        request_hash,
        str(review_id),
    )
    return (
        request_hash,
        ExceptionRecord(
            exception_id=exception_id,
            repository=repository,
            pull_request_number=pull_request_number,
            exception_type=request.exception_type,
            reason=request.reason,
            approved_by=approver,
            approved_at=approved_at,
            expires_at=request.expires_at,
            follow_up_required=request.follow_up_required,
            follow_up_due=request.follow_up_due,
            artifact_sha256=request_hash,
            approved_commit_sha=approved_commit,
            approved_tree_hash=approved_tree,
            github_review_id=review_id,
        ),
        SanitizedFile(
            path=request_path,
            content=artifact_content,
            sha256=request_hash,
            redactions=(),
        ),
    )


def _parse_exception_request(content: bytes | None) -> ExceptionRequest | None:
    if content is None:
        return None
    if len(content) > 10_000 or b"\x00" in content:
        raise ValueError("HVE Audit exception request is invalid or exceeds 10 KB")
    try:
        request = ExceptionRequest.model_validate_json(content)
    except ValueError as exc:
        raise ValueError("HVE Audit exception request is invalid") from exc
    safe_reason, findings = sanitize_text(request.reason)
    if findings or safe_reason != request.reason:
        raise ValueError("HVE Audit exception reason contains sensitive data")
    return request


def _validate_exception_request(
    request: ExceptionRequest,
    policy: EffectivePolicy,
    now: datetime,
) -> None:
    if request.expires_at <= now or request.expires_at > now + timedelta(
        days=policy.exception_max_days
    ):
        raise ValueError("exception expiry must be in the future and within policy limits")
    if request.follow_up_due is not None and (
        request.follow_up_due <= now or request.follow_up_due > request.expires_at
    ):
        raise ValueError("exception follow-up must be due before the exception expires")


def _review_roles(login: str, policy: EffectivePolicy) -> set[str]:
    matches = {
        role
        for role, users in policy.approval_roles.items()
        if login.casefold() in {user.casefold() for user in users}
    }
    if "pr_reviewer" in policy.approval_roles:
        if login.casefold() in {user.casefold() for user in policy.approval_roles["pr_reviewer"]}:
            matches.add("pr_reviewer")
    else:
        matches.add("pr_reviewer")
    return matches


def sync_pull_request_events(
    client: GitHubClient,
    store: LocalArchive,
    snapshot: EvidenceSnapshot,
    policy: EffectivePolicy,
    *,
    tenant: str,
    git_repository: GitRepository,
) -> dict[str, int | str]:
    repository = snapshot.source.repository
    pull_number = snapshot.change.pull_request_number
    source_tree_hash = snapshot.metadata.get("source_tree_hash", "")
    if pull_number is None:
        raise ValueError("pull request traceability requires a pull request number")
    counts = {"approvals": 0, "issues": 0, "test_runs": 0, "releases": 0}
    statuses: dict[str, str] = {}
    collected_approvals = collect_approvals(
        client,
        git_repository,
        repository_name=repository,
        pull_request_number=pull_number,
        final_head_sha=snapshot.change.final_head_sha,
        source_tree_hash=source_tree_hash,
        files=[(artifact.path, artifact.sha256) for artifact in snapshot.artifacts],
        policy=policy,
    )
    approvals_by_id: dict[tuple[int, str], ApprovalRecord] = {}
    fallback: dict[tuple[str, str, str], ApprovalRecord] = {}
    stored_approvals = store.list_approvals(
        tenant=tenant, repository=repository, pull_request_number=pull_number
    )
    for approval in (*snapshot.approvals, *stored_approvals, *collected_approvals):
        if approval.github_review_id is not None:
            approvals_by_id[(approval.github_review_id, approval.role.casefold())] = approval
        else:
            fallback[
                (
                    approval.approver.casefold(),
                    approval.role,
                    approval.approved_at.isoformat(),
                )
            ] = approval
    approvals = [*approvals_by_id.values(), *fallback.values()]
    authoritative_ids = {
        (approval.github_review_id, approval.role.casefold())
        for approval in collected_approvals
        if approval.github_review_id is not None
    }
    for approval in approvals:
        store.save_approval(
            approval,
            tenant=tenant,
            repository=repository,
            authoritative=(approval.github_review_id, approval.role.casefold())
            in authoritative_ids,
        )
        store.save_trace_link(
            TraceLink(
                link_id=_stable_id(
                    tenant,
                    repository,
                    "approval",
                    str(approval.github_review_id or approval.approved_at.isoformat()),
                    approval.role,
                ),
                tenant=tenant,
                repository=repository,
                relation="approval",
                source_id=f"PR-{pull_number}",
                target_id=str(approval.github_review_id or approval.approver),
                source_sha256=approval.artifact_sha256,
                recorded_at=datetime.now(UTC),
                recorded_by="github-reviews",
                verified=(
                    approval.review_state == "approved"
                    and approval.source_commit_sha == snapshot.change.final_head_sha
                ),
            )
        )
        counts["approvals"] += 1
    issues_enabled = policy.integrations.github_issues
    for work_item in snapshot.change.work_item_ids:
        match = re.fullmatch(
            r"(?:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#)?#?([0-9]+)",
            work_item.strip(),
        )
        if (
            issues_enabled
            and match
            and (not match.group(1) or match.group(1).casefold() == repository.casefold())
        ):
            number = int(match.group(2))
            owner, name = repository.split("/", 1)
            try:
                _, issue = client.request(
                    "GET",
                    f"/repos/{quote(owner)}/{quote(name)}/issues/{number}",
                )
            except GitHubError as exc:
                if exc.status not in {403, 404}:
                    raise
                issue = None
            if issue:
                target = str(issue.get("html_url", ""))
                verified = bool(target and issue.get("number") == number)
            else:
                target = work_item
                verified = False
        else:
            target = work_item
            verified = False
        link = TraceLink(
            link_id=_stable_id(
                tenant,
                repository,
                "work_item",
                f"PR-{pull_number}",
                work_item,
                target,
            ),
            tenant=tenant,
            repository=repository,
            relation="work_item",
            source_id=f"PR-{pull_number}",
            target_id=target,
            source_sha256=None,
            recorded_at=datetime.now(UTC),
            recorded_by="hve-audit",
            verified=verified,
        )
        store.save_trace_link(link)
        if verified:
            counts["issues"] += 1

    if policy.integrations.actions:
        try:
            runs = client.list_workflow_runs(repository, head_sha=snapshot.change.final_head_sha)
        except GitHubError as exc:
            if exc.status not in {403, 404, 410}:
                raise
            statuses["actions"] = f"unavailable (HTTP {exc.status})"
            runs = []
        for run in runs:
            run_id = str(run.get("id", ""))
            conclusion = str(run.get("conclusion") or "in_progress")
            if not run_id:
                continue
            store.save_trace_link(
                TraceLink(
                    link_id=_stable_id(tenant, repository, "test_run", run_id),
                    tenant=tenant,
                    repository=repository,
                    relation="test",
                    source_id=snapshot.change.final_head_sha,
                    target_id=run_id,
                    source_sha256=source_tree_hash or None,
                    recorded_at=datetime.now(UTC),
                    recorded_by="github-actions",
                    verified=conclusion == "success",
                )
            )
            counts["test_runs"] += 1

    if policy.integrations.releases:
        try:
            releases = client.list_releases(repository)
        except GitHubError as exc:
            if exc.status not in {403, 404, 410}:
                raise
            statuses["release_status"] = f"unavailable (HTTP {exc.status})"
            releases = []
        merge_sha = None
        if releases:
            try:
                pull_request = client.get_pull_request(repository, pull_number)
            except GitHubError as exc:
                if exc.status not in {403, 404, 410}:
                    raise
                statuses["release_status"] = f"pull request unavailable (HTTP {exc.status})"
            else:
                head = pull_request.get("head")
                candidate = pull_request.get("merge_commit_sha")
                if (
                    pull_request.get("merged") is True
                    and isinstance(head, dict)
                    and head.get("sha") == snapshot.change.final_head_sha
                    and isinstance(candidate, str)
                    and re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", candidate)
                ):
                    merge_sha = candidate
        for release in releases:
            tag = release.get("tag_name")
            release_id = release.get("id")
            release_url = release.get("html_url")
            if not tag or not release_id:
                continue
            resolved_sha, _ = _tag_commit_matches(client, repository, str(tag), merge_sha or "")
            verified = bool(
                merge_sha
                and resolved_sha
                and _commit_is_ancestor(client, repository, merge_sha, resolved_sha)
            )
            store.save_trace_link(
                TraceLink(
                    link_id=_stable_id(
                        tenant,
                        repository,
                        "release",
                        snapshot.change.final_head_sha,
                        str(release_id),
                    ),
                    tenant=tenant,
                    repository=repository,
                    relation="release",
                    source_id=snapshot.change.final_head_sha,
                    target_id=str(release_url or tag),
                    source_sha256=source_tree_hash or None,
                    recorded_at=datetime.now(UTC),
                    recorded_by="github-releases",
                    verified=verified,
                )
            )
            if verified:
                counts["releases"] += 1
    return {**counts, **statuses}


def collect_approvals(
    client: GitHubClient,
    repository: GitRepository,
    *,
    repository_name: str,
    pull_request_number: int,
    final_head_sha: str,
    source_tree_hash: str,
    files: list[tuple[str, str]],
    policy: EffectivePolicy,
    review_cutoff: datetime | None = None,
) -> list[ApprovalRecord]:
    if pull_request_number < 1:
        raise ValueError("pull request number must be positive")
    plan_hashes = sorted(
        (path, digest) for path, digest in files if artifact_kind_for_path(path).value == "plan"
    )
    reviews = client.list_reviews(repository_name, pull_request_number)
    records: list[ApprovalRecord] = []
    for review in reviews:
        user = review.get("user") or {}
        login = user.get("login")
        commit_sha = review.get("commit_id")
        submitted_at = review.get("submitted_at")
        state = str(review.get("state", "")).casefold()
        if not login or not commit_sha or not submitted_at:
            continue
        review_state = {
            "approved": "approved",
            "changes_requested": "changes_requested",
            "commented": "commented",
            "dismissed": "dismissed",
        }.get(state)
        if review_state is None:
            continue
        try:
            reviewed_at = datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))
            review_id = int(review["id"])
        except (ValueError, KeyError, TypeError):
            continue
        if reviewed_at.utcoffset() is None or (
            review_cutoff is not None and reviewed_at > review_cutoff
        ):
            continue
        try:
            reviewed_tree_hash = (
                source_tree_hash
                if commit_sha == final_head_sha
                else repository.source_tree_hash(str(commit_sha))
            )
        except GitError:
            reviewed_tree_hash = "0" * 64
        roles = _review_roles(str(login), policy)
        for role in sorted(roles):
            if role in {"technical_lead", "architect"} and plan_hashes:
                artifact_hash = "0" * 64
                for plan_path, current_hash in plan_hashes:
                    try:
                        content = repository.file_content(str(commit_sha), plan_path)
                        if len(content) > MAX_FILE_BYTES or b"\x00" in content:
                            continue
                        sanitized, _ = sanitize_text(content.decode("utf-8"))
                    except (GitError, UnicodeDecodeError, EvidenceSecurityError):
                        continue
                    reviewed_hash = hashlib.sha256(sanitized.encode("utf-8")).hexdigest()
                    if reviewed_hash == current_hash:
                        artifact_hash = reviewed_hash
                        break
            else:
                artifact_hash = reviewed_tree_hash
            records.append(
                ApprovalRecord(
                    approver=str(login),
                    role=role,
                    approved_at=reviewed_at,
                    artifact_sha256=artifact_hash,
                    source_commit_sha=commit_sha,
                    pull_request_number=pull_request_number,
                    review_state=review_state,  # type: ignore[arg-type]
                    github_review_id=review_id,
                )
            )
    return records


def sync_security_findings(
    client: GitHubClient,
    store: LocalArchive,
    repository: str,
    *,
    tenant: str,
    policy: EffectivePolicy,
) -> dict[str, str | int]:
    enabled = {
        "code_scanning": policy.integrations.code_scanning,
        "secret_scanning": policy.integrations.secret_scanning,
        "dependabot": policy.integrations.dependabot,
    }
    result: dict[str, str | int] = {}
    for kind, is_enabled in enabled.items():
        if not is_enabled:
            result[kind] = "disabled"
            continue
        try:
            alerts = client.list_security_alerts(repository, kind)
        except GitHubError as exc:
            if exc.status not in {403, 404, 410}:
                raise
            unavailable = SecurityFinding(
                finding_id=f"unavailable:{kind}",
                tenant=tenant,
                repository=repository,
                source=kind,  # type: ignore[arg-type]
                severity="unknown",
                state="unavailable",
                title=f"{kind.replace('_', ' ')} data unavailable (HTTP {exc.status})",
            )
            store.save_finding(unavailable)
            result[kind] = "unavailable"
            continue
        store.clear_unavailable_findings(
            tenant=tenant,
            repository=repository,
            source=kind,
        )
        for alert in alerts:
            finding = _finding_from_alert(kind, tenant, repository, alert)
            store.save_finding(finding)
        result[kind] = len(alerts)
    return result


def _finding_from_alert(
    kind: str, tenant: str, repository: str, alert: dict[str, Any]
) -> SecurityFinding:
    number = str(alert.get("number") or alert.get("id") or "")
    if kind == "code_scanning":
        rule = alert.get("rule") or {}
        severity = (
            rule.get("security_severity_level") or rule.get("severity") or "unknown"
        ).casefold()
        state = (alert.get("state") or "open").casefold()
        title = str(rule.get("description") or "Code scanning alert")
        url = alert.get("html_url")
    elif kind == "secret_scanning":
        severity = "high"
        state = (alert.get("state") or "open").casefold()
        title = f"Secret scanning alert: {alert.get('secret_type', 'unknown type')}"
        url = alert.get("html_url")
    else:
        vulnerability = alert.get("security_vulnerability") or {}
        severity = (vulnerability.get("severity") or "unknown").casefold()
        state = (alert.get("state") or "open").casefold()
        package = (alert.get("dependency") or {}).get("package") or {}
        title = f"Dependency alert: {package.get('name', 'unknown package')}"
        url = alert.get("html_url")

    normalized_state = {
        "open": "open",
        "dismissed": "dismissed",
        "fixed": "fixed",
        "resolved": "closed",
    }.get(state, "unavailable")
    normalized_severity = (
        severity if severity in {"critical", "high", "medium", "low", "warning"} else "unknown"
    )
    return SecurityFinding(
        finding_id=f"{kind}:{number}",
        tenant=tenant,
        repository=repository,
        source=kind,  # type: ignore[arg-type]
        severity=normalized_severity,  # type: ignore[arg-type]
        state=normalized_state,  # type: ignore[arg-type]
        title=title[:500],
        url=str(url) if url else None,
        first_seen=_parse_date(alert.get("created_at")),
        resolved_at=_parse_date(alert.get("fixed_at") or alert.get("resolved_at")),
    )


def _parse_date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _tag_commit_matches(
    client: GitHubClient, repository: str, tag: str, commit_sha: str
) -> tuple[str | None, bool]:
    owner, name = repository.split("/", 1)
    path = f"/repos/{quote(owner)}/{quote(name)}/git/ref/tags/{quote(tag, safe='')}"
    try:
        _, reference = client.request("GET", path)
    except GitHubError as exc:
        if exc.status in {403, 404}:
            return None, False
        raise
    obj = reference.get("object") or {}
    sha = obj.get("sha")
    if obj.get("type") == "tag" and sha:
        try:
            _, annotated = client.request(
                "GET", f"/repos/{quote(owner)}/{quote(name)}/git/tags/{quote(sha)}"
            )
            sha = (annotated.get("object") or {}).get("sha")
        except GitHubError as exc:
            if exc.status in {403, 404}:
                return None, False
            raise
    return (str(sha) if sha else None), bool(sha == commit_sha)


def _commit_is_ancestor(
    client: GitHubClient, repository: str, ancestor_sha: str, descendant_sha: str
) -> bool:
    if not all(
        re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", sha)
        for sha in (ancestor_sha, descendant_sha)
    ):
        return False
    if ancestor_sha.casefold() == descendant_sha.casefold():
        return True
    owner, name = repository.split("/", 1)
    try:
        _, comparison = client.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(name)}/compare/{ancestor_sha}...{descendant_sha}",
        )
    except GitHubError as exc:
        if exc.status in {403, 404, 409, 410}:
            return False
        raise
    if not isinstance(comparison, dict):
        raise GitHubError(502, "invalid_compare_response", "commit comparison is not an object")
    merge_base = comparison.get("merge_base_commit")
    return (
        comparison.get("status") in {"ahead", "identical"}
        and type(comparison.get("behind_by")) is int
        and comparison.get("behind_by") == 0
        and isinstance(merge_base, dict)
        and str(merge_base.get("sha", "")).casefold() == ancestor_sha.casefold()
    )
