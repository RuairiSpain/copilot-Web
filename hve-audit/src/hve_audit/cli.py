"""Command-line administration for HVE Audit IQ."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from hve_audit import __version__
from hve_audit.archive import (
    audit_repository_name,
    create_snapshot,
    finish_operation,
    push_snapshot,
    snapshot_audit_repository,
    start_operation,
)
from hve_audit.attestation import sign_remote_snapshot, verify_remote_snapshot
from hve_audit.copilot_metrics import MetricsError, fetch_organization_metrics
from hve_audit.dashboard import write_dashboard
from hve_audit.enforcement import DEFAULT_CHECK_CONTEXT, verify_effective_check
from hve_audit.git import GitError, GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.index import import_audit_repository
from hve_audit.models import (
    EffectivePolicy,
    EvidenceSnapshot,
    PolicyDocument,
    PolicySettings,
    Profile,
    RepositoryRegistration,
)
from hve_audit.policy import (
    PolicyEngine,
    PolicyError,
    load_policy,
    load_policy_content,
    write_policy,
)
from hve_audit.recovery import reconcile_local, retry_remote_archives
from hve_audit.reporting import VIEWS, build_report
from hve_audit.retention import (
    apply_local_prune,
    apply_remote_partition_prune,
    plan_local_prune,
    plan_remote_partition_prune,
    set_remote_snapshot_protection,
)
from hve_audit.storage import LocalArchive, StoreError
from hve_audit.traceability import sync_pull_request_events, sync_security_findings
from hve_audit.validation import validate_snapshot


def build_parser() -> argparse.ArgumentParser:
    """Create the administration CLI parser."""
    parser = argparse.ArgumentParser(
        prog="hve-audit",
        description="GitHub-native evidence-driven SDLC governance.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--store",
        type=Path,
        help="local evidence store (defaults to HVE_AUDIT_HOME or the user data directory)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create a starter policy file")
    init.add_argument("--file", type=Path, default=Path(".hve-audit.yaml"))
    init.add_argument("--profile", choices=[item.value for item in Profile], default="standard")
    init.add_argument("--force", action="store_true")

    policy = commands.add_parser("policy", help="inspect and validate policy")
    policy_commands = policy.add_subparsers(dest="policy_command", required=True)
    for action in ("validate", "get"):
        command = policy_commands.add_parser(action)
        command.add_argument("--file", type=Path, default=Path(".hve-audit.yaml"))
    set_profile = policy_commands.add_parser("set-profile", help="set the local policy profile")
    set_profile.add_argument("--file", type=Path, default=Path(".hve-audit.yaml"))
    set_profile.add_argument("--profile", choices=[item.value for item in Profile], required=True)

    onboard = commands.add_parser(
        "onboard", help="register the current repository or discover an organization"
    )
    _add_policy_files(onboard)
    onboard.add_argument("--root", type=Path, default=Path("."))
    onboard.add_argument("--organization", help="discover all repositories in this organization")
    onboard.add_argument(
        "--repository", help="explicit repository owner/name from an event payload"
    )
    onboard.add_argument("--include-forks", action="store_true")
    onboard.add_argument("--include-archived", action="store_true")
    onboard.add_argument(
        "--provision", action="store_true", help="create or verify its private audit repository"
    )
    onboard.add_argument(
        "--re-onboard",
        action="store_true",
        help="re-enable a disabled registration after removing the remote offboarding topic",
    )
    onboard.add_argument("--partition", choices=["monthly", "annual", "none"], default="monthly")

    offboard = commands.add_parser(
        "offboard", help="disable governance for a registered repository"
    )
    offboard.add_argument("--repository", help="owner/name; defaults to the current Git remote")

    status = commands.add_parser("status", help="show local governance status")
    status.add_argument(
        "--tenant", help="GitHub organization or owner; inferred from origin when omitted"
    )

    archive = commands.add_parser(
        "archive", help="capture, validate, and optionally upload evidence"
    )
    _add_policy_files(archive)
    archive.add_argument("--root", type=Path, default=Path("."))
    archive.add_argument("--pull-request", type=int)
    archive.add_argument("--base-sha")
    archive.add_argument("--reviewed-commit-sha")
    archive.add_argument("--test-execution-sha")
    archive.add_argument("--work-item", action="append", default=[])
    archive.add_argument("--label", action="append", default=[])
    archive.add_argument("--work-item-type")
    archive.add_argument("--production-impact", action="store_true")
    archive.add_argument("--hve-version")
    archive.add_argument(
        "--category",
        choices=["unmerged", "abandoned", "failed", "operational"],
        default="unmerged",
    )
    archive.add_argument("--active", action="store_true")
    archive.add_argument("--protected", action="store_true")
    archive.add_argument("--upload", action="store_true")
    archive.add_argument("--partition", choices=["monthly", "annual", "none"], default="monthly")

    validate = commands.add_parser(
        "validate", help="validate a stored snapshot against current source"
    )
    _add_policy_files(validate)
    validate.add_argument("--root", type=Path, default=Path("."))
    validate.add_argument("--repository")
    validate.add_argument("--snapshot-id")

    restore = commands.add_parser("restore", help="restore historical evidence as labeled context")
    restore.add_argument("snapshot_id")
    restore.add_argument("--repository")
    restore.add_argument("--tenant")
    restore.add_argument("--destination", type=Path, default=Path("."))
    restore.add_argument("--path", action="append", dest="paths")
    restore.add_argument("--force", action="store_true")

    reconcile = commands.add_parser(
        "reconcile", help="inspect local state and retry eligible archives"
    )
    _add_policy_files(reconcile)
    reconcile.add_argument("--root", type=Path, default=Path("."))
    reconcile.add_argument("--retry-remote", action="store_true")
    reconcile.add_argument("--partition", choices=["monthly", "annual", "none"], default="monthly")

    retention = commands.add_parser("retention", help="preview or apply local retention")
    retention_commands = retention.add_subparsers(dest="retention_command", required=True)
    for action in ("preview", "prune"):
        command = retention_commands.add_parser(action)
        _add_policy_files(command)
        command.add_argument("--root", type=Path, default=Path("."))
        command.add_argument("--repository")
        command.add_argument("--apply", action="store_true")
        command.add_argument(
            "--verify-pr-status",
            action="store_true",
            help="query GitHub before pruning pull-request evidence",
        )
    for action in ("remote-preview", "remote-prune"):
        command = retention_commands.add_parser(action)
        _add_policy_files(command)
        command.add_argument("--root", type=Path, default=Path("."))
        command.add_argument("--repository", help="source repository owner/name")
        command.add_argument("--audit-repository", required=True, help="partition owner/name")
        command.add_argument("--apply", action="store_true")
        command.add_argument("--confirm-repository")
    sweep = retention_commands.add_parser(
        "sweep", help="preview or apply expired private audit partitions in an organization"
    )
    _add_policy_files(sweep)
    sweep.add_argument("--organization", required=True)
    sweep.add_argument("--apply", action="store_true")
    protect = retention_commands.add_parser("protect", help="protect or unprotect a snapshot")
    protect.add_argument("snapshot_id")
    protect.add_argument("--repository")
    protect.add_argument("--protected", action=argparse.BooleanOptionalAction, default=True)
    protect.add_argument(
        "--audit-repository",
        help="also persist protection state in the remote audit manifest",
    )

    exceptions = commands.add_parser("exception", help="inspect recorded governance exceptions")
    exception_commands = exceptions.add_subparsers(dest="exception_command", required=True)
    exception_list = exception_commands.add_parser("list")
    exception_list.add_argument("--repository")
    exception_list.add_argument("--tenant")

    report = commands.add_parser("report", help="generate an aggregate governance report")
    _add_policy_files(report)
    report.add_argument("view", choices=sorted(VIEWS))
    report.add_argument("--tenant")
    report.add_argument("--root", type=Path, default=Path("."))
    report.add_argument(
        "--metrics-download-host",
        help="trusted exact HTTPS hostname for GitHub's signed aggregate usage report",
    )

    dashboard = commands.add_parser("dashboard", help="write a static HTML governance dashboard")
    dashboard.add_argument("--tenant", required=True)
    dashboard.add_argument("--output", type=Path, required=True)

    investigation = commands.add_parser("investigate", help="search archived evidence locally")
    investigation.add_argument("query")
    investigation.add_argument("--tenant")
    investigation.add_argument("--repository")

    index = commands.add_parser("index", help="rebuild local evidence from remote archives")
    index_commands = index.add_subparsers(dest="index_command", required=True)
    rebuild = index_commands.add_parser("rebuild")
    rebuild.add_argument("--audit-repository", action="append", required=True, metavar="OWNER/NAME")
    rebuild.add_argument(
        "--trusted-signing-key",
        type=Path,
        help="require every snapshot to have a signature by this trusted public key",
    )

    attest = commands.add_parser("attest", help="sign or verify a remote snapshot manifest")
    attest_commands = attest.add_subparsers(dest="attest_command", required=True)
    for action in ("sign", "verify"):
        command = attest_commands.add_parser(action)
        command.add_argument("snapshot_id")
        command.add_argument("--audit-repository", required=True)
        command.add_argument("--key", type=Path, required=True)

    traceability = commands.add_parser(
        "traceability", help="sync GitHub traceability for a snapshot"
    )
    trace_commands = traceability.add_subparsers(dest="trace_command", required=True)
    sync = trace_commands.add_parser("sync")
    _add_policy_files(sync)
    sync.add_argument("snapshot_id")
    sync.add_argument("--tenant")
    sync.add_argument("--repository")

    doctor = commands.add_parser("doctor", help="check the local installation and repository")
    doctor.add_argument("--root", type=Path, default=Path("."))
    doctor.add_argument(
        "--github", action="store_true", help="verify effective branch rules on GitHub"
    )
    doctor.add_argument("--branch", default="main")
    doctor.add_argument("--expected-check", default=DEFAULT_CHECK_CONTEXT)
    doctor.add_argument("--required-approvals", type=int, default=1)
    doctor.add_argument("--governance-repository")
    doctor.add_argument("--governance-sha")
    doctor.add_argument("--workflow-path", default=".github/workflows/hve-audit-merge-guard.yml")

    ruleset = commands.add_parser("ruleset", help="provision GitHub merge enforcement")
    ruleset_commands = ruleset.add_subparsers(dest="ruleset_command", required=True)
    provision = ruleset_commands.add_parser("provision")
    provision.add_argument("--repository")
    provision.add_argument("--root", type=Path, default=Path("."))
    provision.add_argument("--branch", default="main")
    provision.add_argument("--check-context", default=DEFAULT_CHECK_CONTEXT)
    provision.add_argument("--required-approvals", type=int, default=1)
    provision.add_argument("--governance-repository", required=True)
    provision.add_argument("--governance-sha", required=True)
    provision.add_argument("--workflow-path", default=".github/workflows/hve-audit-merge-guard.yml")

    for name in ("merge-guard", "post-merge-archive"):
        guard = commands.add_parser(
            name,
            help=(
                "validate current pull-request evidence for a required check"
                if name == "merge-guard"
                else "validate and archive evidence after GitHub confirms the PR was merged"
            ),
        )
        _add_policy_files(guard)
        guard.add_argument("--root", type=Path, default=Path("."))
        guard.add_argument("--repository")
        guard.add_argument("--pull-request", type=int, required=True)
        guard.add_argument("--base-sha", required=True)
        guard.add_argument("--head-sha", required=True)
        guard.add_argument("--reviewed-commit-sha")
        guard.add_argument("--test-execution-sha")
        guard.add_argument("--work-item", action="append", default=[])
        guard.add_argument("--label", action="append", default=[])
        guard.add_argument("--work-item-type")
        guard.add_argument("--production-impact", action="store_true")
        guard.add_argument("--hve-version")
        guard.add_argument("--upload", action="store_true")
        guard.add_argument("--partition", choices=["monthly", "annual", "none"], default="monthly")

    return parser


def _add_policy_files(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--organization-policy", type=Path)
    parser.add_argument("--central-policy", type=Path)
    parser.add_argument("--repository-policy", type=Path)


def _repository(root: Path, explicit: str | None = None) -> str:
    return explicit or GitRepository(root).remote_repository()


def _tenant(repository: str, explicit: str | None = None) -> str:
    return explicit or repository.split("/", 1)[0].casefold()


def _effective_policy(
    args: argparse.Namespace,
    *,
    root: Path | None = None,
    changed_paths: list[str] | None = None,
    labels: list[str] | None = None,
    work_item_type: str | None = None,
    production_impact: bool = False,
    repository_policy: PolicyDocument | None = None,
    comparison_repository_policy: PolicyDocument | None = None,
) -> EffectivePolicy:
    organization_path = getattr(args, "organization_policy", None)
    central_path = getattr(args, "central_policy", None)
    repository_path = getattr(args, "repository_policy", None)
    organization = load_policy(organization_path) if organization_path else PolicyDocument()
    central = load_policy(central_path) if central_path else None
    if repository_path is None and root is not None:
        candidate = root / ".hve-audit.yaml"
        repository_path = candidate if candidate.is_file() else None
    if repository_policy is None and repository_path:
        repository_policy = load_policy(repository_path)
    engine = PolicyEngine()
    effective = engine.resolve(
        organization,
        central,
        repository_policy,
        changed_paths=changed_paths,
        labels=labels,
        work_item_type=work_item_type,
        production_impact=production_impact,
    )
    if comparison_repository_policy is not None:
        comparison = engine.resolve(
            organization,
            central,
            comparison_repository_policy,
            changed_paths=changed_paths,
            labels=labels,
            work_item_type=work_item_type,
            production_impact=production_impact,
        )
        if comparison != effective:
            raise PolicyError(
                "effective repository policy at the merge parent differs from the pull-request base"
            )
    return effective


def _json(value: Any) -> None:
    print(json.dumps(value, sort_keys=True, indent=2, default=str))


def _snapshot_output(snapshot: EvidenceSnapshot) -> dict[str, Any]:
    payload = snapshot.model_dump(mode="json")
    if payload.get("exception") is not None:
        payload["exception"]["reason"] = "[omitted from CLI output]"
    return payload


def _local_store(path: Path | None) -> LocalArchive:
    return LocalArchive(path)


def _policy_sha(policy: EffectivePolicy) -> str:
    payload = json.dumps(policy.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _repository_policy_at_revision(git: GitRepository, revision: str) -> PolicyDocument:
    if not git.file_exists(revision, ".hve-audit.yaml"):
        return PolicyDocument()
    try:
        content = git.file_content(revision, ".hve-audit.yaml")
    except GitError:
        raise
    return load_policy_content(content, source=f"repository policy at {revision}")


def _trusted_pr_policies(
    git: GitRepository, base_sha: str, *, merge_commit_sha: str | None = None
) -> tuple[PolicyDocument, PolicyDocument | None]:
    policy = _repository_policy_at_revision(git, base_sha)
    parent_policy = (
        _repository_policy_at_revision(git, git.first_parent(merge_commit_sha))
        if merge_commit_sha is not None
        else None
    )
    return policy, parent_policy


def _is_audit_repository_name(name: str) -> bool:
    return bool(re.search(r"-hve-audit(?:-\d{4}(?:-\d{2})?)?$", name, re.IGNORECASE))


def _onboard_organization(args: argparse.Namespace, store: LocalArchive) -> int:
    organization = args.organization
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization):
        raise ValueError("organization must be a GitHub owner slug")
    if args.organization_policy:
        policy_organization = load_policy(args.organization_policy).organization
        if policy_organization and policy_organization.casefold() != organization.casefold():
            raise PolicyError("organization policy does not match the requested organization")
    client = GitHubClient()
    policy = _effective_policy(args)
    registrations = {
        item.repository.casefold(): item for item in store.list_registrations(tenant=organization)
    }
    processed: list[str] = []
    skipped: list[str] = []
    failures: list[dict[str, str]] = []
    repositories = client.list_organization_repositories(organization)
    for item in repositories:
        repository = str(item["full_name"])
        name = repository.split("/", 1)[1]
        is_audit_repository = _is_audit_repository_name(name)
        try:
            if (
                (item.get("fork") is True and not args.include_forks)
                or (item.get("archived") is True and not args.include_archived)
                or is_audit_repository
            ):
                skipped.append(repository)
                continue
            topics = {topic.casefold() for topic in client.get_repository_topics(repository)}
            if "hve-audit-offboarded" in topics:
                skipped.append(repository)
                continue
            existing = registrations.get(repository.casefold())
            if (
                existing is not None
                and not existing.enabled
                and not getattr(args, "re_onboard", False)
            ):
                skipped.append(repository)
                continue
            audit_repository = existing.audit_repository if existing else None
            if args.provision:
                candidate = audit_repository_name(repository, datetime.now(UTC), args.partition)
                target = (
                    audit_repository if args.partition == "none" and audit_repository else candidate
                )
                client.ensure_private_repository(
                    target, f"Private HVE Audit evidence for {repository}"
                )
                audit_repository = audit_repository or target
            registration = RepositoryRegistration(
                tenant=organization,
                repository=repository,
                audit_repository=audit_repository,
                policy_sha256=_policy_sha(policy),
                onboarded_at=datetime.now(UTC),
            )
            store.register_repository(registration)
            processed.append(repository)
        except (GitHubError, StoreError) as exc:
            failures.append({"repository": repository, "error": str(exc)})
    _json(
        {
            "organization": organization,
            "repositories_discovered": len(repositories),
            "repositories_processed": processed,
            "repositories_skipped": skipped,
            "failures": failures,
            "automatic_discovery_requires_scheduled_workflow": True,
        }
    )
    return 1 if failures else 0


def _handle(args: argparse.Namespace, store: LocalArchive | None) -> int:
    if args.command == "init":
        document = PolicyDocument(hve_audit=PolicySettings(profile=args.profile))
        write_policy(args.file, document, force=args.force)
        print(f"Created policy: {args.file}")
        return 0

    if args.command == "policy":
        document = load_policy(args.file)
        if args.policy_command == "validate":
            print(f"Policy valid: {args.file}")
            return 0
        if args.policy_command == "get":
            print(json.dumps(document.model_dump(mode="json"), sort_keys=True, indent=2))
            return 0
        updated = document.model_copy(
            update={
                "hve_audit": document.hve_audit.model_copy(
                    update={"profile": Profile(args.profile)}
                )
            }
        )
        write_policy(args.file, updated, force=True)
        print(f"Updated profile in {args.file}")
        return 0

    if args.command == "attest":
        client = GitHubClient()
        if args.attest_command == "sign":
            attestation_result = sign_remote_snapshot(
                client, args.audit_repository, args.snapshot_id, private_key=args.key
            )
        else:
            attestation_result = verify_remote_snapshot(
                client, args.audit_repository, args.snapshot_id, public_key=args.key
            )
        _json(attestation_result)
        return 0

    if args.command == "ruleset" and args.ruleset_command == "provision":
        raise PolicyError(
            "active enforcement provisioning is disabled until approval and merge-queue "
            "handling have been remediated and verified"
        )

    if store is None:
        raise ValueError("the local evidence store is not initialized")

    registration: RepositoryRegistration | None

    if args.command == "onboard":
        if args.organization and not args.repository:
            return _onboard_organization(args, store)
        if args.repository:
            repository = args.repository
            owner, separator, name = repository.partition("/")
            if (
                not separator
                or not name
                or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            ):
                raise ValueError("repository must be in owner/name form")
            client = GitHubClient()
            source_info = client.get_repository(repository)
            if source_info.get("archived") is True or source_info.get("fork") is True:
                raise PolicyError("archived or forked repositories are not eligible for onboarding")
            if _is_audit_repository_name(name):
                raise PolicyError("HVE Audit archive repositories cannot be onboarded as sources")
            if "hve-audit-offboarded" in {
                topic.casefold() for topic in client.get_repository_topics(repository)
            }:
                _json({"status": "skipped", "reason": "repository is offboarded"})
                return 0
            if args.organization and owner.casefold() != args.organization.casefold():
                raise PolicyError("repository owner does not match the requested organization")
            tenant = owner
            policy = _effective_policy(args)
            existing = next(
                (
                    item
                    for item in store.list_registrations(tenant=tenant)
                    if item.repository.casefold() == repository.casefold()
                ),
                None,
            )
            if existing is not None and not existing.enabled and not args.re_onboard:
                _json(
                    {
                        "status": "skipped",
                        "reason": "repository is offboarded",
                        "registration": existing.model_dump(mode="json"),
                    }
                )
                return 0
            audit_repo = existing.audit_repository if existing else None
            if args.provision:
                candidate = audit_repository_name(repository, datetime.now(UTC), args.partition)
                target = audit_repo if args.partition == "none" and audit_repo else candidate
                client.ensure_private_repository(
                    target, f"Private HVE Audit evidence for {repository}"
                )
                audit_repo = audit_repo or target
            registration = RepositoryRegistration(
                tenant=tenant,
                repository=repository,
                audit_repository=audit_repo,
                policy_sha256=_policy_sha(policy),
                onboarded_at=existing.onboarded_at if existing else datetime.now(UTC),
            )
            store.register_repository(registration)
            _json(registration.model_dump(mode="json"))
            return 0
        root = args.root.resolve(strict=True)
        repository = _repository(root)
        ignored_examples = GitRepository(root).ignored_tracking_examples()
        if ignored_examples:
            print(
                "Warning: Git ignores example evidence paths "
                f"({', '.join(ignored_examples)}); new evidence may not be committed.",
                file=sys.stderr,
            )
        tenant = _tenant(repository)
        policy = _effective_policy(args, root=root)
        audit_repo = None
        existing_registrations = store.list_registrations(tenant=tenant)
        existing = next(
            (
                item
                for item in existing_registrations
                if item.repository.casefold() == repository.casefold()
            ),
            None,
        )
        if existing is not None and not existing.enabled and not args.re_onboard:
            _json({"status": "skipped", "reason": "repository is offboarded"})
            return 0
        client = GitHubClient()
        if "hve-audit-offboarded" in {
            topic.casefold() for topic in client.get_repository_topics(repository)
        }:
            _json({"status": "skipped", "reason": "repository is offboarded"})
            return 0
        if args.provision:
            client = GitHubClient()
            candidate = audit_repository_name(repository, datetime.now(UTC), args.partition)
            previous = existing.audit_repository if existing else None
            target = previous if args.partition == "none" and previous else candidate
            client.ensure_private_repository(target, f"Private HVE Audit evidence for {repository}")
            audit_repo = previous or target
        registration = RepositoryRegistration(
            tenant=tenant,
            repository=repository,
            audit_repository=audit_repo,
            policy_sha256=_policy_sha(policy),
            onboarded_at=existing.onboarded_at if existing else datetime.now(UTC),
        )
        store.register_repository(registration)
        _json(registration.model_dump(mode="json"))
        return 0

    if args.command == "offboard":
        root = Path(".").resolve(strict=True)
        repository = _repository(root, args.repository)
        client = GitHubClient()
        source_info = client.get_repository(repository)
        remote_marker = False
        if source_info.get("archived") is not True:
            try:
                client.set_repository_topic(repository, "hve-audit-offboarded", enabled=True)
                remote_marker = True
            except GitHubError as exc:
                remote_marker = False
                remote_marker_error = str(exc)
        else:
            remote_marker_error = "archived repositories cannot accept topic updates"
        registration = store.offboard_repository(tenant=_tenant(repository), repository=repository)
        payload = registration.model_dump(mode="json")
        payload["remote_offboarding_marker"] = remote_marker
        if not remote_marker:
            payload["remote_offboarding_marker_error"] = locals().get(
                "remote_marker_error", "remote topic marker could not be updated"
            )
        _json(payload)
        return 0

    if args.command == "status":
        root = Path(".").resolve(strict=True)
        tenant = args.tenant
        if tenant is None:
            tenant = _tenant(_repository(root))
        registrations = store.list_registrations(tenant=tenant)
        _json(
            {
                "tenant": tenant,
                "repositories": [
                    {
                        **item.model_dump(mode="json"),
                        "snapshot_count": len(
                            store.list_snapshots(tenant=tenant, repository=item.repository)
                        ),
                        "incomplete_operations": len(
                            store.incomplete_operations(tenant=tenant, repository=item.repository)
                        ),
                    }
                    for item in registrations
                ],
            }
        )
        return 0

    if args.command == "archive":
        root = args.root.resolve(strict=True)
        repository = _repository(root)
        tenant = _tenant(repository)
        registration = next(
            (
                item
                for item in store.list_registrations(tenant=tenant)
                if item.repository.casefold() == repository.casefold()
            ),
            None,
        )
        if registration is not None and not registration.enabled:
            raise PolicyError("governance is disabled because this repository is offboarded")
        if args.upload:
            upload_client = GitHubClient()
            if "hve-audit-offboarded" in {
                topic.casefold() for topic in upload_client.get_repository_topics(repository)
            }:
                raise PolicyError("governance is disabled because this repository is offboarded")
        else:
            upload_client = None
        git = GitRepository(root)
        changed = git.changed_files(args.base_sha) if args.base_sha else []
        policy = _effective_policy(
            args,
            root=root,
            changed_paths=changed,
            labels=args.label,
            work_item_type=args.work_item_type,
            production_impact=args.production_impact,
        )
        if not policy.enabled:
            raise PolicyError("governance is disabled for this repository")
        operation = start_operation(
            store, tenant=tenant, repository=repository, operation="archive"
        )
        snapshot_id: str | None = None
        try:
            snapshot, validation = create_snapshot(
                root=root,
                tenant=tenant,
                repository_name=repository,
                policy=policy,
                store=store,
                pull_request_number=args.pull_request,
                base_sha=args.base_sha,
                reviewed_commit_sha=args.reviewed_commit_sha,
                test_execution_sha=args.test_execution_sha,
                work_item_ids=args.work_item,
                labels=args.label,
                work_item_type=args.work_item_type,
                production_impact=args.production_impact,
                hve_version=args.hve_version,
                category=args.category,
                active=args.active,
                protected=args.protected,
                github_client=upload_client,
            )
            snapshot_id = snapshot.snapshot_id
            remote = None
            if upload_client is not None and validation["valid"]:
                audit_repository = snapshot_audit_repository(snapshot, args.partition, registration)
                upload_client.ensure_private_repository(
                    audit_repository,
                    f"Private HVE Audit evidence for {repository}",
                )
                if registration is not None and not registration.audit_repository:
                    registration = registration.model_copy(
                        update={"audit_repository": audit_repository}
                    )
                    store.register_repository(registration)
                operation = finish_operation(
                    store,
                    operation,
                    state="running",
                    snapshot_id=snapshot.snapshot_id,
                    audit_repository=audit_repository,
                )
                remote = push_snapshot(
                    snapshot,
                    store,
                    upload_client,
                    partition=args.partition,
                    audit_repository=audit_repository,
                )
            final_operation = finish_operation(
                store,
                operation,
                state=(
                    "completed"
                    if validation["valid"] and (remote or upload_client is None)
                    else "failed"
                ),
                snapshot_id=snapshot.snapshot_id,
                error_code=None if validation["valid"] else "evidence_validation_failed",
                error_message=None
                if validation["valid"]
                else "evidence validation failed; upload blocked",
            )
        except (GitHubError, StoreError, GitError, ValueError) as exc:
            finish_operation(
                store,
                operation,
                state="failed",
                snapshot_id=snapshot_id,
                error_code=getattr(exc, "code", "archive_failed"),
                error_message=str(exc)[:500],
            )
            raise
        _json(
            {
                "snapshot": _snapshot_output(snapshot),
                "validation": validation,
                "remote": remote,
                "operation": final_operation.model_dump(mode="json"),
            }
        )
        return 0 if validation["valid"] and (upload_client is None or remote) else 1

    if args.command in {"merge-guard", "post-merge-archive"}:
        root = args.root.resolve(strict=True)
        repository = _repository(root, args.repository)
        git = GitRepository(root)
        head_sha = git.commit_sha()
        if head_sha != args.head_sha:
            raise PolicyError("checked-out commit does not match the pull-request head SHA")
        client = GitHubClient()
        client.get_repository(repository)
        if "hve-audit-offboarded" in {
            topic.casefold() for topic in client.get_repository_topics(repository)
        }:
            raise PolicyError("governance is disabled because this repository is offboarded")
        registration = next(
            (
                item
                for item in store.list_registrations(tenant=_tenant(repository))
                if item.repository.casefold() == repository.casefold()
            ),
            None,
        )
        if registration is not None and not registration.enabled:
            raise PolicyError("governance is disabled because this repository is offboarded")
        pull_request = client.get_pull_request(repository, args.pull_request)
        is_post_merge = args.command == "post-merge-archive"
        if (
            (not is_post_merge and pull_request.get("state") != "open")
            or (
                is_post_merge
                and (
                    pull_request.get("state") != "closed" or pull_request.get("merged") is not True
                )
            )
            or (pull_request.get("head") or {}).get("sha") != args.head_sha
            or (pull_request.get("base") or {}).get("sha") != args.base_sha
        ):
            raise PolicyError(
                "pull-request state, head or base does not match the requested operation"
            )
        merge_commit_sha = pull_request.get("merge_commit_sha") if is_post_merge else None
        if is_post_merge and (
            not isinstance(merge_commit_sha, str)
            or not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", merge_commit_sha)
        ):
            raise PolicyError("GitHub did not provide a valid merged commit SHA")
        merged_at = None
        if is_post_merge:
            merged_at_raw = pull_request.get("merged_at")
            try:
                if not isinstance(merged_at_raw, str):
                    raise ValueError("missing merge timestamp")
                merged_at = datetime.fromisoformat(merged_at_raw.replace("Z", "+00:00"))
                if merged_at.utcoffset() is None or merged_at > datetime.now(UTC):
                    raise ValueError("invalid merge timestamp")
            except ValueError as exc:
                raise PolicyError("GitHub did not provide a valid merge timestamp") from exc
        labels = [
            str(item["name"])
            for item in pull_request.get("labels", [])
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        changed = git.changed_files(args.base_sha)
        if is_post_merge and not isinstance(merge_commit_sha, str):
            raise PolicyError("GitHub did not provide a valid merged commit SHA")
        trusted_repo_policy, parent_repo_policy = _trusted_pr_policies(
            git, args.base_sha, merge_commit_sha=merge_commit_sha if is_post_merge else None
        )
        tenant = _tenant(repository)
        policy = _effective_policy(
            args,
            root=root,
            changed_paths=changed,
            labels=labels,
            work_item_type=args.work_item_type,
            production_impact=args.production_impact,
            repository_policy=trusted_repo_policy,
            comparison_repository_policy=parent_repo_policy,
        )
        snapshot, validation = create_snapshot(
            root=root,
            tenant=tenant,
            repository_name=repository,
            policy=policy,
            store=store,
            pull_request_number=args.pull_request,
            base_sha=args.base_sha,
            reviewed_commit_sha=args.reviewed_commit_sha,
            test_execution_sha=args.test_execution_sha,
            work_item_ids=args.work_item,
            labels=labels,
            work_item_type=args.work_item_type,
            production_impact=args.production_impact,
            hve_version=args.hve_version,
            github_client=client,
            category="merged" if is_post_merge else "unmerged",
            merge_commit_sha=merge_commit_sha,
            merged_at=merged_at,
            pull_request_author=pull_request.get("user"),
        )
        remote = None
        if validation["valid"] and args.upload:
            audit_repository = snapshot_audit_repository(snapshot, args.partition, registration)
            post_merge_operation = (
                start_operation(
                    store,
                    tenant=tenant,
                    repository=repository,
                    operation="archive",
                    audit_repository=audit_repository,
                )
                if is_post_merge
                else None
            )
            if post_merge_operation is not None:
                finish_operation(
                    store, post_merge_operation, state="running", snapshot_id=snapshot.snapshot_id
                )
            try:
                remote = push_snapshot(
                    snapshot,
                    store,
                    client,
                    partition=args.partition,
                    audit_repository=audit_repository,
                    provision=False,
                )
            except (GitHubError, StoreError, GitError, ValueError) as exc:
                if post_merge_operation is not None:
                    finish_operation(
                        store,
                        post_merge_operation,
                        state="failed",
                        snapshot_id=snapshot.snapshot_id,
                        error_code=getattr(exc, "code", "archive_failed"),
                        error_message=str(exc)[:500],
                    )
                raise
            if post_merge_operation is not None:
                finish_operation(
                    store, post_merge_operation, state="completed", snapshot_id=snapshot.snapshot_id
                )
        _json(
            {
                "snapshot": _snapshot_output(snapshot),
                "validation": validation,
                "remote": remote,
            }
        )
        return 0 if validation["valid"] and (not args.upload or remote) else 1

    if args.command == "validate":
        root = args.root.resolve(strict=True)
        repository = _repository(root, args.repository)
        tenant = _tenant(repository)
        snapshots = store.list_snapshots(tenant=tenant, repository=repository)
        if args.snapshot_id:
            snapshot = store.get_snapshot(args.snapshot_id, tenant=tenant, repository=repository)
        elif snapshots:
            snapshot = snapshots[-1]
        else:
            raise StoreError("no local evidence snapshots found for this repository")
        policy = _effective_policy(
            args,
            root=root,
            changed_paths=snapshot.change.changed_files,
            labels=snapshot.change.labels,
            work_item_type=snapshot.change.work_item_type,
            production_impact=snapshot.change.production_impact,
        )
        report = validate_snapshot(
            snapshot,
            policy,
            GitRepository(root),
            store,
            expected_repository=repository,
            approvals=store.list_approvals(
                tenant=tenant,
                repository=repository,
                pull_request_number=snapshot.change.pull_request_number,
            )
            or None,
        )
        store.save_validation_report(report, tenant=tenant)
        _json(report.model_dump(mode="json"))
        return 0 if report.valid else 1

    if args.command == "restore":
        tenant = args.tenant
        repository = args.repository
        if repository is None:
            repository = GitRepository(Path(".")).remote_repository()
        tenant = _tenant(repository, tenant)
        snapshot = store.get_snapshot(args.snapshot_id, tenant=tenant, repository=repository)
        restored = store.restore(
            snapshot,
            args.destination,
            selected_paths=set(args.paths) if args.paths else None,
            force=args.force,
        )
        _json(
            {
                "snapshot_id": snapshot.snapshot_id,
                "restored_paths": [str(path) for path in restored],
            }
        )
        return 0

    if args.command == "reconcile":
        root = args.root.resolve(strict=True)
        repository = _repository(root)
        tenant = _tenant(repository)
        result: dict[str, Any] = reconcile_local(store, tenant=tenant, repository=repository)
        if args.retry_remote:
            registration = store.get_registration(tenant=tenant, repository=repository)
            if not registration.audit_repository:
                raise StoreError("repository has no provisioned audit repository")

            def recovery_policy(snapshot: EvidenceSnapshot) -> EffectivePolicy:
                repository_policy = None
                parent_policy = None
                if snapshot.change.pull_request_number is not None:
                    if not snapshot.change.base_sha:
                        raise PolicyError("pull-request recovery requires its recorded base SHA")
                    merge_sha = snapshot.metadata.get("merge_commit_sha")
                    if snapshot.category == "merged" and not merge_sha:
                        raise PolicyError("merged recovery requires its recorded merge commit SHA")
                    repository_policy, parent_policy = _trusted_pr_policies(
                        GitRepository(root),
                        snapshot.change.base_sha,
                        merge_commit_sha=merge_sha if snapshot.category == "merged" else None,
                    )
                return _effective_policy(
                    args,
                    root=root,
                    changed_paths=snapshot.change.changed_files,
                    labels=snapshot.change.labels,
                    work_item_type=snapshot.change.work_item_type,
                    production_impact=snapshot.change.production_impact,
                    repository_policy=repository_policy,
                    comparison_repository_policy=parent_policy,
                )

            result["remote_retries"] = retry_remote_archives(
                store,
                GitHubClient(),
                tenant=tenant,
                repository=repository,
                partition=args.partition,
                root=root,
                policy_resolver=recovery_policy,
            )
        _json(result)
        remote_retries = result.get("remote_retries")
        recovery_failed = isinstance(remote_retries, dict) and (
            bool(remote_retries.get("failed_operations"))
            or bool(remote_retries.get("blocked_operations"))
        )
        return 1 if result.get("missing_or_corrupt_artifacts") or recovery_failed else 0

    if args.command == "retention":
        if args.retention_command == "protect":
            root = Path(".").resolve(strict=True)
            repository = _repository(root, args.repository)
            tenant = _tenant(repository)
            remote_snapshot = None
            if args.audit_repository and args.protected:
                remote_snapshot = set_remote_snapshot_protection(
                    GitHubClient(),
                    args.audit_repository,
                    args.snapshot_id,
                    protected=True,
                    source_repository=repository,
                )
            local_snapshot = store.set_snapshot_protection(
                args.snapshot_id,
                tenant=tenant,
                repository=repository,
                protected=args.protected,
            )
            if args.audit_repository and not args.protected:
                remote_snapshot = set_remote_snapshot_protection(
                    GitHubClient(),
                    args.audit_repository,
                    args.snapshot_id,
                    protected=False,
                    source_repository=repository,
                )
            _json(
                {
                    "local": local_snapshot.model_dump(mode="json"),
                    "remote": remote_snapshot.model_dump(mode="json")
                    if remote_snapshot is not None
                    else None,
                }
            )
            return 0
        if args.retention_command == "sweep":
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.organization):
                raise ValueError("organization must be a GitHub owner slug")
            policy = _effective_policy(args)
            client = GitHubClient()
            scanned: list[dict[str, Any]] = []
            failures: list[dict[str, str]] = []
            for item in client.list_organization_repositories(args.organization):
                audit_repository_value = item.get("full_name")
                description = item.get("description")
                if (
                    not isinstance(audit_repository_value, str)
                    or not isinstance(description, str)
                    or not description.startswith("Private HVE Audit evidence for ")
                    or item.get("private") is not True
                ):
                    continue
                audit_repository = audit_repository_value
                source_repository = description.removeprefix("Private HVE Audit evidence for ")
                if not re.fullmatch(
                    rf"{re.escape(args.organization)}/[A-Za-z0-9_.-]+",
                    source_repository,
                    re.IGNORECASE,
                ):
                    continue
                name = audit_repository.split("/", 1)[-1]
                monthly = re.fullmatch(r".+-hve-audit-(\d{4})-(\d{2})", name, re.IGNORECASE)
                annual = re.fullmatch(r".+-hve-audit-(\d{4})", name, re.IGNORECASE)
                if monthly:
                    year, month = (int(part) for part in monthly.groups())
                    if not 1 <= month <= 12:
                        failures.append(
                            {"repository": audit_repository, "error": "invalid partition month"}
                        )
                        continue
                    partition_date = datetime(year, month, 1, tzinfo=UTC)
                    partition = "monthly"
                elif annual:
                    partition_date = datetime(int(annual.group(1)), 1, 1, tzinfo=UTC)
                    partition = "annual"
                else:
                    continue
                if (
                    audit_repository_name(source_repository, partition_date, partition).casefold()
                    != audit_repository.casefold()
                ):
                    continue
                try:
                    plan = plan_remote_partition_prune(
                        client,
                        audit_repository,
                        policy,
                        source_repository=source_repository,
                    )
                    applied: dict[str, str | bool] = {"applied": False}
                    if args.apply and plan.delete_repository:
                        applied = apply_remote_partition_prune(
                            client,
                            plan,
                            apply=True,
                            confirm_repository=audit_repository,
                        )
                    scanned.append(
                        {
                            "audit_repository": audit_repository,
                            "source_repository": source_repository,
                            "status": "skipped_empty" if plan.empty_partition else "evaluated",
                            "expired_snapshot_ids": list(plan.snapshot_ids),
                            "protected_snapshot_ids": list(plan.protected_snapshot_ids),
                            "delete_repository": plan.delete_repository,
                            **applied,
                        }
                    )
                except (GitHubError, StoreError, ValueError) as exc:
                    failures.append({"repository": audit_repository, "error": str(exc)})
            _json(
                {
                    "organization": args.organization,
                    "applied": args.apply,
                    "repositories_scanned": len(scanned),
                    "results": scanned,
                    "failures": failures,
                }
            )
            return 1 if failures else 0
        root = args.root.resolve(strict=True)
        if args.retention_command in {"remote-preview", "remote-prune"}:
            source_repository = _repository(root, args.repository)
            policy = _effective_policy(args, root=root)
            client = GitHubClient()
            plan = plan_remote_partition_prune(
                client,
                args.audit_repository,
                policy,
                source_repository=source_repository,
            )
            result = {
                "audit_repository": plan.repository,
                "expired_snapshot_ids": list(plan.snapshot_ids),
                "protected_snapshot_ids": list(plan.protected_snapshot_ids),
                "delete_repository": plan.delete_repository,
                "source_repository": source_repository,
                "applied": False,
            }
            if args.retention_command == "remote-prune" and args.apply:
                result.update(
                    apply_remote_partition_prune(
                        client,
                        plan,
                        apply=True,
                        confirm_repository=args.confirm_repository,
                    )
                )
            _json(result)
            return 0

        repository = _repository(root, args.repository)
        tenant = _tenant(repository)
        policy = _effective_policy(args, root=root)
        open_pull_request_numbers: set[int] | None = None
        if args.verify_pr_status:
            open_pull_request_numbers = {
                int(item["number"])
                for item in GitHubClient().list_open_pull_requests(repository)
                if item.get("number") is not None
            }
        plan = plan_local_prune(
            store,
            policy,
            tenant=tenant,
            repository=repository,
            open_pull_request_numbers=open_pull_request_numbers,
        )
        result = {
            "repository": plan.repository,
            "tenant": plan.tenant,
            "expired_snapshot_ids": list(plan.snapshot_ids),
            "protected_snapshot_ids": list(plan.protected_snapshot_ids),
            "applied": False,
        }
        if args.retention_command == "prune" and args.apply:
            if args.verify_pr_status:
                open_pull_request_numbers = {
                    int(item["number"])
                    for item in GitHubClient().list_open_pull_requests(repository)
                    if item.get("number") is not None
                }
                current_plan = plan_local_prune(
                    store,
                    policy,
                    tenant=tenant,
                    repository=repository,
                    open_pull_request_numbers=open_pull_request_numbers,
                )
                if current_plan.snapshot_ids != plan.snapshot_ids:
                    raise StoreError(
                        "local retention candidates changed; create a new preview before pruning"
                    )
                plan = current_plan
            result.update(apply_local_prune(store, plan, apply=True))
        _json(result)
        return 0

    if args.command == "exception":
        repository = args.repository
        tenant = args.tenant
        if repository is None:
            repository = GitRepository(Path(".")).remote_repository()
        tenant = _tenant(repository, tenant)
        _json(
            [
                item.model_dump(mode="json")
                for item in store.list_exceptions(tenant=tenant, repository=repository)
            ]
        )
        return 0

    if args.command == "report":
        tenant = args.tenant
        if tenant is None:
            tenant = _tenant(GitRepository(args.root).remote_repository())
        policy = _effective_policy(args, root=args.root.resolve(strict=True))
        if args.view == "security":
            enabled = (
                policy.integrations.code_scanning
                or policy.integrations.secret_scanning
                or policy.integrations.dependabot
            )
            registrations = [
                item for item in store.list_registrations(tenant=tenant) if item.enabled
            ]
            if enabled and registrations:
                try:
                    client = GitHubClient()
                except GitHubError as exc:
                    print(f"Security refresh unavailable (HTTP {exc.status})", file=sys.stderr)
                else:
                    for registration in registrations:
                        try:
                            sync_security_findings(
                                client,
                                store,
                                registration.repository,
                                tenant=tenant,
                                policy=policy,
                            )
                        except GitHubError as exc:
                            print(
                                f"Security refresh unavailable for {registration.repository} "
                                f"(HTTP {exc.status})",
                                file=sys.stderr,
                            )
        report_result = build_report(store, tenant=tenant, view=args.view)
        if args.view == "finops" and policy.integrations.copilot_usage:
            if args.metrics_download_host:
                try:
                    report_result["data"] = fetch_organization_metrics(
                        GitHubClient(),
                        organization=tenant,
                        download_host=args.metrics_download_host,
                    )
                except (GitHubError, MetricsError) as exc:
                    reason = (
                        f"GitHub API unavailable (HTTP {exc.status})"
                        if isinstance(exc, GitHubError)
                        else str(exc)
                    )
                    report_result["data"] = {
                        "status": "unavailable",
                        "reason": reason,
                    }
                    print(f"Copilot usage refresh unavailable: {reason}", file=sys.stderr)
                    _json(report_result)
                    return 1
            else:
                report_result["data"]["reason"] = (
                    "A trusted --metrics-download-host is required for the replacement API"
                )
        _json(report_result)
        return 0

    if args.command == "dashboard":
        reports = {view: build_report(store, tenant=args.tenant, view=view) for view in VIEWS}
        write_dashboard(args.output, reports)
        print(f"Wrote governance dashboard: {args.output}")
        return 0

    if args.command == "investigate":
        tenant = args.tenant
        if tenant is None:
            tenant = _tenant(GitRepository(Path(".")).remote_repository())
        _json(store.search(args.query, tenant=tenant, repository=args.repository))
        return 0

    if args.command == "index" and args.index_command == "rebuild":
        client = GitHubClient()
        results = []
        failures = []
        for audit_repository in args.audit_repository:
            try:
                results.append(
                    import_audit_repository(
                        store,
                        client,
                        audit_repository,
                        trusted_signing_key=args.trusted_signing_key,
                    )
                )
            except (GitHubError, StoreError, ValueError) as exc:
                failures.append({"audit_repository": audit_repository, "error": str(exc)})
        _json({"results": results, "failures": failures})
        return 1 if failures else 0

    if args.command == "traceability":
        root = Path(".").resolve(strict=True)
        repository = _repository(root, args.repository)
        tenant = _tenant(repository, args.tenant)
        snapshot = store.get_snapshot(args.snapshot_id, tenant=tenant, repository=repository)
        policy = _effective_policy(args, root=root)
        _json(
            sync_pull_request_events(
                GitHubClient(),
                store,
                snapshot,
                policy,
                tenant=tenant,
                git_repository=GitRepository(root),
            )
        )
        return 0

    if args.command == "doctor":
        root = args.root.resolve(strict=True)
        doctor_result: dict[str, Any] = {"version": __version__, "root": str(root), "checks": []}
        git = GitRepository(root)
        doctor_result["repository"] = git.remote_repository()
        doctor_result["head_sha"] = git.commit_sha()
        doctor_result["checks"].append({"name": "git", "status": "ok"})
        ignored_examples = git.ignored_tracking_examples()
        doctor_result["checks"].append(
            {
                "name": "tracking_gitignore",
                "status": "warning" if ignored_examples else "ok",
                "ignored_examples": ignored_examples,
            }
        )
        store.list_registrations(tenant=_tenant(doctor_result["repository"]))
        doctor_result["checks"].append({"name": "local_store", "status": "ok"})
        if args.github:
            if not args.governance_repository or not args.governance_sha:
                raise ValueError(
                    "doctor --github requires --governance-repository and --governance-sha"
                )
            effective = verify_effective_check(
                GitHubClient(),
                doctor_result["repository"],
                branch=args.branch,
                check_context=args.expected_check,
                required_approvals=args.required_approvals,
                governance_repository=args.governance_repository,
                governance_sha=args.governance_sha,
                workflow_path=args.workflow_path,
            )
            doctor_result["checks"].append(
                {
                    "name": "required_merge_check",
                    "status": "ok" if effective["required"] else "missing",
                    "details": effective,
                }
            )
            doctor_result["checks"].append(
                {
                    "name": "enforcement_readiness",
                    "status": "warning",
                    "details": (
                        "Approval-event and merge-queue handling have not been verified; "
                        "do not enable enforcement."
                    ),
                }
            )
        _json(doctor_result)
        return 0 if all(item["status"] == "ok" for item in doctor_result["checks"]) else 1

    raise ValueError(f"unsupported command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command-line interface."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        store = (
            _local_store(args.store)
            if args.command not in {"init", "policy", "attest", "ruleset"}
            else None
        )
        return _handle(args, store)
    except (
        GitError,
        GitHubError,
        PolicyError,
        StoreError,
        ValidationError,
        ValueError,
        OSError,
    ) as exc:
        print(f"hve-audit: error: {exc}", file=sys.stderr)
        return 2
