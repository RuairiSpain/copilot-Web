"""GitHub ruleset provisioning and effective merge-check verification."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

from hve_audit.github import GitHubClient, GitHubError

RULESET_NAME = "HVE Audit Merge Guard"
DEFAULT_CHECK_CONTEXT = "Validate evidence"


def _validate_branch(branch: str) -> None:
    if (
        not branch
        or branch.startswith("/")
        or branch.endswith("/")
        or ".." in branch.split("/")
        or not re.fullmatch(r"[A-Za-z0-9._/-]+", branch)
    ):
        raise ValueError("branch must be a safe literal branch name")


def _validate_required_approvals(required_approvals: int) -> None:
    if type(required_approvals) is not int or not 0 <= required_approvals <= 6:
        raise ValueError("required approvals must be an integer from 0 to 6")


def ruleset_payload(
    branch: str, check_context: str, *, required_approvals: int = 1
) -> dict[str, Any]:
    _validate_branch(branch)
    if not check_context.strip() or len(check_context) > 100:
        raise ValueError("required check context must contain 1 to 100 characters")
    _validate_required_approvals(required_approvals)
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": [f"refs/heads/{branch}"], "exclude": []}},
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": True,
                    "required_status_checks": [{"context": check_context}],
                },
            },
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": required_approvals,
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": required_approvals > 0,
                    "required_review_thread_resolution": True,
                },
            },
        ],
        "bypass_actors": [],
    }


def _has_required_check(
    rules: list[dict[str, Any]], check_context: str, *, require_strict: bool
) -> bool:
    for rule in rules:
        if rule.get("type") != "required_status_checks":
            continue
        parameters = rule.get("parameters") or {}
        checks = parameters.get("required_status_checks") or []
        contexts = {
            item.get("context")
            for item in checks
            if isinstance(item, dict) and isinstance(item.get("context"), str)
        }
        if check_context in contexts and (
            not require_strict or parameters.get("strict_required_status_checks_policy") is True
        ):
            return True
    return False


def provision_ruleset(
    client: GitHubClient,
    repository: str,
    *,
    branch: str,
    check_context: str = DEFAULT_CHECK_CONTEXT,
    required_approvals: int = 1,
    governance_repository: str,
    governance_sha: str,
    workflow_path: str = ".github/workflows/hve-audit-merge-guard.yml",
) -> dict[str, Any]:
    """Create an organization ruleset; required-workflow rules are not repository-scoped."""
    expected = ruleset_payload(branch, check_context, required_approvals=required_approvals)
    if not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", governance_sha):
        raise ValueError("governance workflow must be pinned to a full commit SHA")
    if (
        not workflow_path.startswith(".github/workflows/")
        or workflow_path.startswith("/")
        or ".." in workflow_path.split("/")
        or "\x00" in workflow_path
    ):
        raise ValueError("governance workflow path must be a safe .github/workflows path")
    governance = client.get_repository(governance_repository)
    repository_id = governance.get("id")
    if not isinstance(repository_id, int):
        raise GitHubError(
            502, "invalid_repository_response", "governance repository id is unavailable"
        )
    client.get_content(governance_repository, workflow_path, ref=governance_sha)
    expected["rules"].append(
        {
            "type": "workflows",
            "parameters": {
                "workflows": [
                    {
                        "path": workflow_path,
                        "repository_id": repository_id,
                        "sha": governance_sha,
                    }
                ]
            },
        }
    )
    owner, repository_name = client._slug(repository)
    expected["conditions"]["repository_name"] = {
        "include": [repository_name],
        "exclude": [],
    }
    named: list[dict[str, Any]] = []
    for summary in client.list_organization_rulesets(owner):
        if summary.get("name") != RULESET_NAME:
            continue
        ruleset_id = summary.get("id")
        if not isinstance(ruleset_id, int):
            continue
        details = client.get_organization_ruleset(owner, ruleset_id)
        if _ruleset_targets_repository(details, repository_name):
            named.append(details)
    if len(named) > 1:
        raise GitHubError(409, "duplicate_rulesets", "multiple HVE Audit rulesets exist")
    if named:
        existing = client.get_organization_ruleset(owner, int(named[0]["id"]))
        conditions = existing.get("conditions") or {}
        ref_name = conditions.get("ref_name") or {}
        is_equivalent = (
            existing.get("target") == expected["target"]
            and existing.get("enforcement") == "active"
            and ref_name.get("include") == expected["conditions"]["ref_name"]["include"]
            and ref_name.get("exclude") == []
            and existing.get("bypass_actors", []) == []
            and _has_required_check(existing.get("rules", []), check_context, require_strict=True)
            and _has_pull_request_review_protection(existing.get("rules", []), required_approvals)
            and (conditions.get("repository_name") or {}).get("include")
            == expected["conditions"]["repository_name"]["include"]
            and (conditions.get("repository_name") or {}).get("exclude") == []
            and _has_required_workflow(
                existing.get("rules", []),
                workflow_path,
                repository_id,
                governance_sha,
            )
        )
        if not is_equivalent:
            raise GitHubError(
                409,
                "ruleset_conflict",
                "existing HVE Audit ruleset differs; review it manually before changing it",
            )
        return {"created": False, "ruleset": existing}

    created = client.create_organization_ruleset(owner, expected)
    ruleset_id = created.get("id")
    if not isinstance(ruleset_id, int):
        raise GitHubError(502, "invalid_ruleset_response", "created ruleset has no numeric id")
    verified = client.get_organization_ruleset(owner, ruleset_id)
    if (
        not _has_required_check(verified.get("rules", []), check_context, require_strict=True)
        or not _has_pull_request_review_protection(verified.get("rules", []), required_approvals)
        or not _has_required_workflow(
            verified.get("rules", []), workflow_path, repository_id, governance_sha
        )
    ):
        raise GitHubError(502, "ruleset_verification_failed", "required check was not verified")
    return {"created": True, "ruleset": verified}


def _ruleset_targets_repository(ruleset: dict[str, Any], repository_name: str) -> bool:
    conditions = ruleset.get("conditions") or {}
    repository_condition = conditions.get("repository_name") or {}
    include = repository_condition.get("include") or []
    exclude = repository_condition.get("exclude") or []
    target = repository_name.casefold()
    return any(
        fnmatch.fnmatchcase(target, str(pattern).casefold()) for pattern in include
    ) and not any(fnmatch.fnmatchcase(target, str(pattern).casefold()) for pattern in exclude)


def _has_pull_request_review_protection(
    rules: list[dict[str, Any]], required_approvals: int = 1
) -> bool:
    for rule in rules:
        if rule.get("type") != "pull_request":
            continue
        parameters = rule.get("parameters") or {}
        count = parameters.get("required_approving_review_count")
        if (
            type(count) is int
            and count >= required_approvals
            and parameters.get("dismiss_stale_reviews_on_push") is True
            and (required_approvals == 0 or parameters.get("require_last_push_approval") is True)
            and parameters.get("required_review_thread_resolution") is True
        ):
            return True
    return False


def _has_required_workflow(
    rules: list[dict[str, Any]],
    workflow_path: str,
    repository_id: int,
    workflow_sha: str,
) -> bool:
    for rule in rules:
        if rule.get("type") != "workflows":
            continue
        parameters = rule.get("parameters") or {}
        workflows = parameters.get("workflows") or []
        if any(
            item.get("path") == workflow_path
            and item.get("repository_id") == repository_id
            and item.get("sha") == workflow_sha
            for item in workflows
            if isinstance(item, dict)
        ):
            return True
    return False


def verify_effective_check(
    client: GitHubClient,
    repository: str,
    *,
    branch: str,
    check_context: str,
    required_approvals: int = 1,
    governance_repository: str | None = None,
    governance_sha: str | None = None,
    workflow_path: str = ".github/workflows/hve-audit-merge-guard.yml",
) -> dict[str, Any]:
    _validate_branch(branch)
    _validate_required_approvals(required_approvals)
    owner, name = client._slug(repository)
    from urllib.parse import quote

    _, response = client.request(
        "GET",
        f"/repos/{quote(owner)}/{quote(name)}/rules/branches/{quote(branch, safe='')}",
    )
    if not isinstance(response, list):
        raise GitHubError(
            502, "invalid_rules_response", "effective branch-rules response is invalid"
        )
    rules = [item for item in response if isinstance(item, dict)]
    satisfied = _has_required_check(rules, check_context, require_strict=True) and (
        _has_pull_request_review_protection(rules, required_approvals)
    )
    if governance_repository is not None or governance_sha is not None:
        if governance_repository is None or governance_sha is None:
            raise ValueError("both governance repository and commit SHA are required")
        governance = client.get_repository(governance_repository)
        repository_id = governance.get("id")
        satisfied = (
            satisfied
            and isinstance(repository_id, int)
            and _has_required_workflow(
                rules,
                workflow_path,
                repository_id,
                governance_sha,
            )
        )
    return {
        "repository": repository,
        "branch": branch,
        "check_context": check_context,
        "required": satisfied,
        "effective_rules": rules,
    }
