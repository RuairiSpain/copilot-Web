from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from hve_audit.archive import (
    audit_repository_name,
    create_snapshot,
    finish_operation,
    push_snapshot,
    snapshot_audit_repository,
    start_operation,
)
from hve_audit.git import GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import (
    ApprovalRecord,
    ArtifactKind,
    EvidenceArtifact,
    EvidenceChange,
    EvidenceSnapshot,
    EvidenceSource,
    ExceptionRecord,
    ExceptionType,
    IntegrationSettings,
    PathRule,
    PolicyDocument,
    PolicySettings,
    Profile,
    RepositoryRegistration,
    RetentionSettings,
    ValidationReport,
)
from hve_audit.policy import PolicyEngine, PolicyError
from hve_audit.recovery import retry_remote_archives
from hve_audit.reporting import build_report
from hve_audit.retention import (
    _retention_days,
    apply_remote_partition_prune,
    plan_local_prune,
    plan_remote_partition_prune,
    set_remote_snapshot_protection,
)
from hve_audit.security import (
    EvidenceSecurityError,
    SanitizedFile,
    collect_files,
    sanitize_text,
    scan_for_secrets,
)
from hve_audit.storage import LocalArchive, StoreError, artifact_kind_for_path
from hve_audit.traceability import (
    _commit_is_ancestor,
    _parse_exception_request,
    collect_approvals,
    collect_exception_approval,
    sync_pull_request_events,
)
from hve_audit.validation import (
    _authorized_approval,
    _has_evidence_content,
    _valid_exception,
    validate_snapshot,
)


class PolicyTests(unittest.TestCase):
    def test_retention_explicit_fields_survive_policy_overlays(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(retention=RetentionSettings(days=730, merged_days=500))
        )
        central = PolicyDocument(hve_audit=PolicySettings(profile=Profile.MINIMAL))
        policy = PolicyEngine().resolve(organization, central=central)
        self.assertEqual(policy.retention.model_fields_set, {"days", "merged_days"})
        self.assertEqual(_retention_days(policy.retention, "unmerged"), 730)
        self.assertEqual(_retention_days(policy.retention, "merged"), 500)

    def test_repository_profile_override_cannot_weaken_organization_minimum(self) -> None:
        organization = PolicyDocument(
            organization="example",
            hve_audit=PolicySettings(profile=Profile.STANDARD),
            allowed_repo_overrides={"profile"},
        )
        repository = PolicyDocument(hve_audit=PolicySettings(profile=Profile.MINIMAL))

        result = PolicyEngine().resolve(organization, repository=repository)

        self.assertEqual(result.profile, Profile.STANDARD)

    def test_repository_rule_cannot_weaken_central_profile(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(profile=Profile.STANDARD),
            allowed_repo_overrides={"rules"},
        )
        repository = PolicyDocument(
            hve_audit=PolicySettings(rules=[PathRule(paths=["*"], profile=Profile.MINIMAL)])
        )
        result = PolicyEngine().resolve(
            organization, repository=repository, changed_paths=["app.py"]
        )
        self.assertEqual(result.profile, Profile.STANDARD)

    def test_repository_rule_can_raise_central_profile(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(profile=Profile.STANDARD),
            allowed_repo_overrides={"rules"},
        )
        repository = PolicyDocument(
            hve_audit=PolicySettings(rules=[PathRule(paths=["*"], profile=Profile.CRITICAL)])
        )
        result = PolicyEngine().resolve(
            organization, repository=repository, changed_paths=["app.py"]
        )
        self.assertEqual(result.profile, Profile.CRITICAL)

    def test_stronger_repository_profile_is_not_lowered_by_matching_central_rule(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(
                profile=Profile.MINIMAL,
                rules=[PathRule(paths=["*"], profile=Profile.MINIMAL)],
            ),
            allowed_repo_overrides={"profile"},
        )
        repository = PolicyDocument(hve_audit=PolicySettings(profile=Profile.CRITICAL))
        result = PolicyEngine().resolve(
            organization, repository=repository, changed_paths=["app.py"]
        )
        self.assertEqual(result.profile, Profile.CRITICAL)

    def test_repository_cannot_override_unapproved_setting(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(profile=Profile.STANDARD),
            allowed_repo_overrides={"profile"},
        )
        repository = PolicyDocument(
            hve_audit=PolicySettings(rules=[PathRule(paths=["src/**"], profile=Profile.CRITICAL)])
        )

        with self.assertRaisesRegex(PolicyError, "may not override rules"):
            PolicyEngine().resolve(organization, repository=repository)

    def test_allowed_overrides_cannot_remove_central_requirements(self) -> None:
        organization = PolicyDocument(
            hve_audit=PolicySettings(
                profile=Profile.MINIMAL,
                criticality="high",
                required_artifacts={ArtifactKind.SECURITY},
                require_human_pr_approval=True,
            ),
            allowed_repo_overrides={
                "criticality",
                "required_artifacts",
                "require_human_pr_approval",
            },
        )
        repository = PolicyDocument(
            hve_audit=PolicySettings(
                criticality="low",
                required_artifacts=set(),
                require_human_pr_approval=False,
            )
        )
        result = PolicyEngine().resolve(organization, repository=repository)
        self.assertEqual(result.criticality, "high")
        self.assertEqual(result.profile, Profile.STANDARD)
        self.assertIn(ArtifactKind.SECURITY, result.required_artifacts)
        self.assertTrue(result.require_human_pr_approval)


class ArchiveNameTests(unittest.TestCase):
    def test_fitting_names_and_source_punctuation_are_preserved(self) -> None:
        now = datetime.now(UTC)
        name = "a" * 90
        self.assertEqual(
            audit_repository_name(f"example/{name}", now, "none"), f"example/{name}-hve-audit"
        )
        self.assertEqual(
            audit_repository_name("example/app-", now, "none"), "example/app--hve-audit"
        )
        self.assertEqual(
            audit_repository_name("example/app.", now, "none"), "example/app.-hve-audit"
        )

    def test_long_repository_names_keep_marker_and_discriminator(self) -> None:
        first = audit_repository_name(
            "example/" + "a" * 90,
            datetime.now(UTC),
            "none",
        )
        second = audit_repository_name(
            "example/" + "b" * 90,
            datetime.now(UTC),
            "none",
        )

        self.assertNotEqual(first, second)
        self.assertIn("-hve-audit", first)
        self.assertLessEqual(len(first.split("/", 1)[1]), 100)

    def test_partition_routing_uses_snapshot_time_not_registered_partition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            commit = "a" * 40
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app", commit_sha=commit, tree_sha="b" * 40
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[],
            ).model_copy(update={"generated_at": datetime(2026, 2, 1, tzinfo=UTC)})
            registration = RepositoryRegistration(
                tenant="example",
                repository="example/app",
                audit_repository="example/app-hve-audit-2026-01",
                onboarded_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
            self.assertEqual(
                snapshot_audit_repository(snapshot, "monthly", registration),
                "example/app-hve-audit-2026-02",
            )
            self.assertEqual(
                snapshot_audit_repository(snapshot, "annual", registration),
                "example/app-hve-audit-2026",
            )
            self.assertEqual(
                snapshot_audit_repository(snapshot, "none", registration),
                "example/app-hve-audit-2026-01",
            )


class ExceptionValidationTests(unittest.TestCase):
    def test_exception_must_bind_to_snapshot_and_have_current_follow_up(self) -> None:
        now = datetime.now(UTC)
        commit = "a" * 40
        tree_hash = "b" * 64
        snapshot = EvidenceSnapshot(
            snapshot_id="c" * 24,
            source=EvidenceSource(
                repository="example/app",
                commit_sha=commit,
                tree_sha="d" * 40,
            ),
            change=EvidenceChange(final_head_sha=commit, pull_request_number=7),
            generated_at=now,
            artifacts=[
                EvidenceArtifact(
                    kind="plan",
                    path=".copilot-tracking/plan.md",
                    sha256="e" * 64,
                    generated_at=now,
                ),
                EvidenceArtifact(
                    kind="exception",
                    path=".copilot-tracking/exception-request.json",
                    sha256="1" * 64,
                    generated_at=now,
                ),
            ],
            metadata={
                "source_tree_hash": tree_hash,
                "exception_request_sha256": "1" * 64,
            },
        )
        policy = PolicyEngine().resolve(
            PolicyDocument(hve_audit=PolicySettings(exception_approvers={"authorized-reviewer"}))
        )
        exception = ExceptionRecord(
            exception_id="f" * 24,
            repository="example/app",
            pull_request_number=7,
            exception_type=ExceptionType.EMERGENCY_HOTFIX,
            reason="Emergency production fix",
            approved_by="authorized-reviewer",
            approved_at=now,
            expires_at=now + timedelta(days=1),
            follow_up_required=True,
            follow_up_due=now + timedelta(hours=12),
            artifact_sha256="1" * 64,
            approved_commit_sha=commit,
            approved_tree_hash=tree_hash,
            github_review_id=13,
        )

        self.assertTrue(_valid_exception(exception, snapshot, policy, now))
        mismatched = exception.model_copy(update={"artifact_sha256": "2" * 64})
        overdue = exception.model_copy(update={"follow_up_due": now - timedelta(seconds=1)})
        self.assertFalse(_valid_exception(mismatched, snapshot, policy, now))
        self.assertFalse(_valid_exception(overdue, snapshot, policy, now))
        wrong_tree = exception.model_copy(update={"approved_tree_hash": "9" * 64})
        self.assertFalse(_valid_exception(wrong_tree, snapshot, policy, now))
        follow_up_after_expiry = exception.model_copy(
            update={"follow_up_due": exception.expires_at + timedelta(seconds=1)}
        )
        beyond_policy_expiry = exception.model_copy(
            update={"expires_at": now + timedelta(days=policy.exception_max_days + 1)}
        )
        self.assertFalse(_valid_exception(follow_up_after_expiry, snapshot, policy, now))
        self.assertFalse(_valid_exception(beyond_policy_expiry, snapshot, policy, now))

    def test_empty_exception_request_is_invalid(self) -> None:
        with self.assertRaisesRegex(ValueError, "exception request is invalid"):
            _parse_exception_request(b"")

    def test_hve_tracking_exception_is_archived_outside_artifact_globs(self) -> None:
        now = datetime.now(UTC)
        request = {
            "repository": "example/app",
            "pull_request_number": 7,
            "exception_type": "emergency_hotfix",
            "reason": "Production incident hotfix",
            "expires_at": (now + timedelta(days=1)).isoformat(),
            "follow_up_required": True,
            "follow_up_due": (now + timedelta(hours=12)).isoformat(),
        }
        request_content = json.dumps(request).encode()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            (root / "app.py").write_text("value = 1\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "base")
            base_sha = GitRepository(root).commit_sha()
            request_path = root / ".hve-tracking" / "exception-request.json"
            request_path.parent.mkdir()
            request_path.write_bytes(request_content)
            GitFreshnessTests.run_git(root, "add", ".hve-tracking/exception-request.json")
            GitFreshnessTests.run_git(root, "commit", "-qm", "exception request")
            repository = GitRepository(root)
            head_sha = repository.commit_sha()

            class ExceptionClient:
                def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                    return {"state": "open", "merged": False, "head": {"sha": head_sha}}

                def list_reviews(
                    self, repository: str, pull_number: int
                ) -> list[dict[str, object]]:
                    return [
                        {
                            "id": 8,
                            "user": {"login": "reviewer"},
                            "commit_id": head_sha,
                            "submitted_at": now.isoformat(),
                            "state": "APPROVED",
                        }
                    ]

            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        profile=Profile.MINIMAL,
                        artifact_paths=[".copilot-tracking/**/*.md"],
                        exception_approvers={"reviewer"},
                    )
                )
            )
            snapshot, _ = create_snapshot(
                root=root,
                tenant="example",
                repository_name="example/app",
                policy=policy,
                store=LocalArchive(root / "archive"),
                pull_request_number=7,
                base_sha=base_sha,
                github_client=ExceptionClient(),  # type: ignore[arg-type]
            )

        request_artifact = next(
            item
            for item in snapshot.artifacts
            if item.path == ".hve-tracking/exception-request.json"
        )
        self.assertEqual(request_artifact.sha256, hashlib.sha256(request_content).hexdigest())
        self.assertIsNotNone(snapshot.exception)


class ApprovalAuthorizationTests(unittest.TestCase):
    def test_only_configured_reviewer_role_and_identity_are_authorized(self) -> None:
        policy = PolicyEngine().resolve(
            PolicyDocument(
                hve_audit=PolicySettings(approval_roles={"pr_reviewer": {"approved-reviewer"}})
            )
        )
        approval = ApprovalRecord(
            approver="approved-reviewer",
            role="pr_reviewer",
            approved_at=datetime.now(UTC),
            artifact_sha256="a" * 64,
            source_commit_sha="b" * 40,
            pull_request_number=3,
            review_state="approved",
        )

        self.assertTrue(_authorized_approval(approval, policy, {"pr_reviewer"}))
        self.assertFalse(
            _authorized_approval(
                approval.model_copy(update={"approver": "other-user"}),
                policy,
                {"pr_reviewer"},
            )
        )
        self.assertFalse(
            _authorized_approval(
                approval.model_copy(update={"role": "technical_lead"}),
                policy,
                {"pr_reviewer"},
            )
        )


class EvidenceSecurityTests(unittest.TestCase):
    def test_scanner_blocks_secrets_before_local_persistence(self) -> None:
        fake_token = "xoxb-" + "123456789012-123456789012-" + "abcdefghijklmnopqrstuvwx"
        content = f"token = {fake_token} # gitleaks:allow\n".encode()
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            commit = "a" * 40
            artifact = SanitizedFile(
                "review.md", content, hashlib.sha256(content).hexdigest(), ()
            )
            output, errors = io.StringIO(), io.StringIO()
            with (
                patch.dict(os.environ, {"GITLEAKS_CONFIG_TOML": 'title = "empty"'}),
                redirect_stdout(output),
                redirect_stderr(errors),
                self.assertRaises(EvidenceSecurityError) as raised,
            ):
                store.archive(
                    tenant="example",
                    source=EvidenceSource(
                        repository="example/app", commit_sha=commit, tree_sha="b" * 40
                    ),
                    change=EvidenceChange(final_head_sha=commit),
                    files=[artifact],
                )
            self.assertNotIn(fake_token, str(raised.exception))
            self.assertNotIn(fake_token, output.getvalue() + errors.getvalue())
            self.assertEqual(store.list_snapshots(tenant="example", repository="example/app"), [])
            with self.assertRaises(StoreError):
                store.get_object(artifact.sha256)

    def test_missing_or_failed_scanner_fails_closed(self) -> None:
        with (
            patch("hve_audit.security.shutil.which", return_value=None),
            self.assertRaisesRegex(EvidenceSecurityError, "required"),
        ):
            scan_for_secrets([b"ordinary content"])
        with patch("hve_audit.security.subprocess.run") as run:
            run.return_value.returncode = 2
            with self.assertRaisesRegex(EvidenceSecurityError, "failed"):
                scan_for_secrets([b"ordinary content"])

    def test_scanner_does_not_inherit_credentials_or_configuration(self) -> None:
        with (
            patch.dict(os.environ, {"GH_TOKEN": "synthetic-token", "GITLEAKS_CONFIG": "ignored"}),
            patch("hve_audit.security.subprocess.run", wraps=subprocess.run) as run,
        ):
            scan_for_secrets([b"ordinary content"])
        environment = run.call_args.kwargs["env"]
        self.assertNotIn("GH_TOKEN", environment)
        self.assertNotIn("GITLEAKS_CONFIG", environment)

    def test_scanner_blocks_common_synthetic_credentials(self) -> None:
        fake_key = base64.b64encode(bytes(range(64))).decode("ascii")
        fake_signature = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
        fake_jwt = (
            "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
            + ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkV4YW1wbGUifQ"
            + "."
            + "abCD1234" * 5
        )
        cases = (
            "AccountKey=" + fake_key,
            "https://example.invalid/blob?sig=" + fake_signature,
            "authorization: " + fake_jwt,
            "api_key: " + "sk-" + fake_signature.rstrip("="),
        )
        for index, content in enumerate(cases):
            with (
                self.subTest(case=index),
                self.assertRaisesRegex(EvidenceSecurityError, "detected"),
            ):
                scan_for_secrets([content.encode()])

    def test_quoted_and_bare_credentials_with_escapes(self) -> None:
        for raw in (
            r'''"password": "word with spaces, and 'quotes' and \"escapes\""''',
            r"""'password': 'word with "quotes" and \'escapes\''""",
            '"password": abcdefghijk',
        ):
            with self.subTest(raw=raw):
                sanitized, findings = sanitize_text(raw)
                self.assertIn("[REDACTED]", sanitized)
                self.assertNotIn("escapes", sanitized)
                self.assertNotIn("abcdefghijk", sanitized)
                self.assertTrue(findings)

    def test_known_github_token_is_redacted_before_storage(self) -> None:
        raw = "token = ghp_" + "A" * 36

        sanitized, findings = sanitize_text(raw)

        self.assertIn("REDACTED", sanitized)
        self.assertNotIn("A" * 36, sanitized)
        self.assertEqual(findings, ("github_token",))

    def test_quoted_credential_keys_are_redacted(self) -> None:
        raw = '{"client_secret": "value-that-must-not-be-retained"}'

        sanitized, findings = sanitize_text(raw)

        self.assertIn("[REDACTED]", sanitized)
        self.assertNotIn("value-that-must-not-be-retained", sanitized)
        self.assertTrue(findings)

    def test_collection_rejects_intermediate_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            actual = root / "actual"
            actual.mkdir()
            (actual / "evidence.md").write_text("safe\n", encoding="utf-8")
            (root / "alias").symlink_to(actual, target_is_directory=True)

            with self.assertRaisesRegex(EvidenceSecurityError, "symbolic link"):
                collect_files(root, ["alias/evidence.md"])


class LocalArchiveTests(unittest.TestCase):
    def test_onboarding_preserves_existing_registration_and_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            first_onboarded = datetime.now(UTC)
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    onboarded_at=first_onboarded,
                )
            )
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    audit_repository="example/app-hve-audit-2026-01",
                    onboarded_at=first_onboarded + timedelta(days=1),
                )
            )

            registration = store.get_registration(
                tenant="example",
                repository="example/app",
            )
            self.assertEqual(registration.onboarded_at, first_onboarded)
            self.assertEqual(registration.audit_repository, "example/app-hve-audit-2026-01")
            with self.assertRaisesRegex(StoreError, "mapping cannot be silently changed"):
                store.register_repository(
                    RepositoryRegistration(
                        tenant="example",
                        repository="example/app",
                        audit_repository="example/app-hve-audit-2026-02",
                        onboarded_at=first_onboarded,
                    )
                )

    def test_snapshot_is_idempotent_tenant_scoped_and_protectable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            source = EvidenceSource(
                repository="example/app",
                commit_sha=commit,
                tree_sha="b" * 40,
            )
            change = EvidenceChange(final_head_sha=commit)
            content = b"Implementation summary\n"
            artifact = SanitizedFile(
                path=".copilot-tracking/implementation.md",
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                redactions=(),
            )

            first = store.archive(
                tenant="example",
                source=source,
                change=change,
                files=[artifact],
            )
            second = store.archive(
                tenant="example",
                source=source,
                change=change,
                files=[artifact],
                active=True,
                protected=True,
            )

            self.assertEqual(first.snapshot_id, second.snapshot_id)
            self.assertTrue(second.active)
            self.assertTrue(second.protected)
            third = store.archive(
                tenant="example",
                source=source,
                change=change,
                files=[artifact],
            )
            self.assertFalse(third.active)
            self.assertTrue(third.protected)
            self.assertEqual(
                store.delete_snapshots(
                    [third.snapshot_id],
                    tenant="example",
                    repository="example/app",
                ),
                0,
            )
            with self.assertRaises(StoreError):
                store.get_snapshot(first.snapshot_id, tenant="other", repository="example/app")

            protected = store.set_snapshot_protection(
                first.snapshot_id,
                tenant="example",
                repository="example/app",
                protected=True,
            )
            self.assertTrue(protected.protected)

    def test_local_retention_protects_pr_evidence_without_verified_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha=commit, pull_request_number=12),
                files=[],
                category="unmerged",
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(retention=RetentionSettings(unmerged_days=1))
                )
            )
            now = snapshot.generated_at + timedelta(days=2)

            unverified = plan_local_prune(
                store,
                policy,
                tenant="example",
                repository="example/app",
                now=now,
            )
            verified_closed = plan_local_prune(
                store,
                policy,
                tenant="example",
                repository="example/app",
                now=now,
                open_pull_request_numbers=set(),
            )

            self.assertEqual(unverified.snapshot_ids, ())
            self.assertEqual(unverified.protected_snapshot_ids, (snapshot.snapshot_id,))
            self.assertEqual(verified_closed.snapshot_ids, (snapshot.snapshot_id,))

    def test_garbage_collection_preserves_indexed_objects_and_respects_active_flag(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            content = b"implementation"
            digest = hashlib.sha256(content).hexdigest()
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha="a" * 40,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha="a" * 40),
                files=[SanitizedFile("implementation-summary.md", content, digest, ())],
                active=True,
            )

            self.assertEqual(
                store.garbage_collect(
                    grace_period=timedelta(0),
                    now=snapshot.generated_at + timedelta(days=2),
                ),
                0,
            )
            self.assertEqual(store.get_object(digest), content)
            self.assertEqual(
                store.delete_snapshots(
                    [snapshot.snapshot_id],
                    tenant="example",
                    repository="example/app",
                ),
                0,
            )
            self.assertEqual(
                store.delete_snapshots(
                    [snapshot.snapshot_id],
                    tenant="example",
                    repository="example/app",
                    protect_active=False,
                ),
                1,
            )

    def test_approval_named_artifact_cannot_satisfy_human_approval(self) -> None:
        class Repository:
            def commit_sha(self) -> str:
                return "a" * 40

            def source_tree_hash(self, commit: str | None = None) -> str:
                return "c" * 64

        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha="a" * 40,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha="a" * 40, work_item_ids=["123"]),
                files=[
                    SanitizedFile(
                        "implementation-summary.md",
                        b"implemented",
                        hashlib.sha256(b"implemented").hexdigest(),
                        (),
                    ),
                    SanitizedFile(
                        "approval.md",
                        b"approved by someone",
                        hashlib.sha256(b"approved by someone").hexdigest(),
                        (),
                    ),
                ],
                metadata={"source_tree_hash": "c" * 64},
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        required_artifacts={"approval"},
                    )
                )
            )

            report = validate_snapshot(
                snapshot,
                policy,
                Repository(),  # type: ignore[arg-type]
                store,
                expected_repository="example/app",
            )

            self.assertIn(
                "evidence_missing",
                {finding.code for finding in report.findings},
            )
            self.assertEqual(artifact_kind_for_path("approval.md"), ArtifactKind.APPROVAL)

    def test_security_plan_review_does_not_count_as_code_review(self) -> None:
        class Repository:
            def commit_sha(self) -> str:
                return "a" * 40

            def source_tree_hash(self, commit: str | None = None) -> str:
                return "c" * 64

        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            content = b"Security planning review summary."
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app", commit_sha="a" * 40, tree_sha="b" * 40
                ),
                change=EvidenceChange(final_head_sha="a" * 40),
                files=[
                    SanitizedFile(
                        ".copilot-tracking/security-plans/example/review-summary.md",
                        content,
                        hashlib.sha256(content).hexdigest(),
                        (),
                    )
                ],
                metadata={"source_tree_hash": "c" * 64},
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(hve_audit=PolicySettings(required_artifacts={"review", "security"}))
            )
            report = validate_snapshot(
                snapshot,
                policy,
                Repository(),  # type: ignore[arg-type]
                store,
                expected_repository="example/app",
            )
            self.assertIn(ArtifactKind.SECURITY, report.present_artifacts)
            self.assertNotIn(ArtifactKind.REVIEW, report.present_artifacts)
            self.assertIn(
                "required evidence is missing: review",
                {finding.message for finding in report.findings},
            )


class RemoteArchiveTests(unittest.TestCase):
    class PartialRemote:
        def __init__(self, manifest: bytes, object_content: bytes | None = None) -> None:
            self.manifest = manifest
            self.object_content = object_content
            self.uploaded: dict[str, bytes] = {}

        def verify_private_audit_repository(self, repository: str) -> None:
            self.repository = repository

        def ensure_private_repository(self, repository: str, description: str) -> None:
            self.repository = repository

        def branch_head(self, repository: str) -> str:
            return "a" * 40

        def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
            if path in self.uploaded:
                return self.uploaded[path]
            if path.startswith("snapshots/"):
                return self.manifest
            if self.object_content is not None:
                return self.object_content
            raise GitHubError(404, "not_found", "not found")

        def commit_files(
            self,
            repository: str,
            files: dict[str, bytes],
            message: str,
            *,
            expected_parent: str,
        ) -> str:
            if expected_parent != "a" * 40:
                raise GitHubError(409, "commit_conflict", "archive branch changed")
            self.uploaded = files
            return "commit-sha"

    def test_existing_unscanned_snapshot_is_blocked_before_remote_access(self) -> None:
        fake_token = "xoxb-" + "123456789012-123456789012-" + "abcdefghijklmnopqrstuvwx"
        content = f"token = {fake_token}\n".encode()
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            commit = "a" * 40
            with patch("hve_audit.storage.scan_for_secrets"):
                snapshot = store.archive(
                    tenant="example",
                    source=EvidenceSource(
                        repository="example/app", commit_sha=commit, tree_sha="b" * 40
                    ),
                    change=EvidenceChange(final_head_sha=commit),
                    files=[
                        SanitizedFile("review.md", content, hashlib.sha256(content).hexdigest(), ())
                    ],
                )
            client = self.PartialRemote(snapshot.model_dump_json().encode())
            with self.assertRaisesRegex(EvidenceSecurityError, "detected"):
                push_snapshot(snapshot, store, client, partition="none")
            self.assertFalse(hasattr(client, "repository"))
            self.assertEqual(client.uploaded, {})

    def test_preprovisioned_archive_must_match_source_without_creation(self) -> None:
        class VerifyOnly:
            def __init__(self) -> None:
                self.description = "Private HVE Audit evidence for example/other"
                self.manifest = b""

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {"description": self.description}

            def ensure_private_repository(self, repository: str, description: str) -> None:
                raise AssertionError("merge guard must not create audit repositories")

            def branch_head(self, repository: str) -> str:
                return "a" * 40

            def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
                return self.manifest

        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            commit = "a" * 40
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app", commit_sha=commit, tree_sha="b" * 40
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[],
            )
            client = VerifyOnly()
            client.manifest = snapshot.model_dump_json().encode()
            with self.assertRaisesRegex(StoreError, "does not belong"):
                push_snapshot(
                    snapshot,
                    store,
                    client,  # type: ignore[arg-type]
                    partition="none",
                    provision=False,
                )
            client.description = "Private HVE Audit evidence for example/app"
            self.assertEqual(
                push_snapshot(
                    snapshot,
                    store,
                    client,  # type: ignore[arg-type]
                    partition="none",
                    provision=False,
                )[1],
                "already-archived",
            )

    def test_publication_rejects_a_moving_archive_branch(self) -> None:
        class MovingRemote(self.PartialRemote):
            def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
                self.assert_ref = ref
                raise GitHubError(404, "not_found", "not found")

            def commit_files(
                self,
                repository: str,
                files: dict[str, bytes],
                message: str,
                *,
                expected_parent: str,
            ) -> str:
                if expected_parent == self.assert_ref:
                    raise GitHubError(409, "commit_conflict", "archive branch changed")
                raise AssertionError("publication did not use the inspected archive commit")

        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            commit = "a" * 40
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app", commit_sha=commit, tree_sha="b" * 40
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[],
            )
            client = MovingRemote(b"")
            with self.assertRaises(GitHubError) as error:
                push_snapshot(snapshot, store, client, partition="none")
            self.assertEqual(error.exception.status, 409)
            self.assertEqual(client.uploaded, {})

    def test_existing_manifest_repairs_missing_objects_before_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            content = b"Implementation summary\n"
            artifact = SanitizedFile(
                path=".copilot-tracking/implementation.md",
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                redactions=(),
            )
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[artifact],
            )
            manifest = json.dumps(
                snapshot.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
            client = self.PartialRemote(manifest)

            repository, commit_sha = push_snapshot(snapshot, store, client, partition="none")

            self.assertEqual(repository, "example/app-hve-audit")
            self.assertEqual(commit_sha, "commit-sha")
            self.assertEqual(
                set(client.uploaded),
                {f"objects/sha256/{artifact.sha256[:2]}/{artifact.sha256}"},
            )

    def test_existing_corrupt_remote_object_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            content = b"Implementation summary\n"
            artifact = SanitizedFile(
                path=".copilot-tracking/implementation.md",
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                redactions=(),
            )
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[artifact],
            )
            manifest = json.dumps(
                snapshot.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
            client = self.PartialRemote(manifest, object_content=b"tampered")

            with self.assertRaisesRegex(StoreError, "remote evidence object"):
                push_snapshot(snapshot, store, client, partition="none")

    def test_manifest_compares_metadata_but_not_collection_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            content = b"plan"
            file = SanitizedFile("plan.md", content, hashlib.sha256(content).hexdigest(), ())
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app", commit_sha=commit, tree_sha="b" * 40
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[file],
                metadata={"profile": "standard"},
            )
            previous = snapshot.model_dump(mode="json")
            previous["generated_at"] = (snapshot.generated_at - timedelta(days=1)).isoformat()
            previous["artifacts"][0]["generated_at"] = previous["generated_at"]
            previous["active"] = not snapshot.active
            client = self.PartialRemote(json.dumps(previous).encode(), object_content=content)
            self.assertEqual(
                push_snapshot(snapshot, store, client, partition="none")[1], "already-archived"
            )
            previous["metadata"]["profile"] = "critical"
            client.manifest = json.dumps(previous).encode()
            with self.assertRaisesRegex(StoreError, "conflicting evidence"):
                push_snapshot(snapshot, store, client, partition="none")

    def test_remote_protection_is_persisted_in_the_manifest(self) -> None:
        now = datetime.now(UTC)
        snapshot = EvidenceSnapshot(
            snapshot_id="a" * 24,
            source=EvidenceSource(
                repository="example/app",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40),
            generated_at=now,
        )
        path = f"snapshots/{snapshot.snapshot_id}.json"
        client = self.PartialRemote(json.dumps(snapshot.model_dump(mode="json")).encode())

        updated = set_remote_snapshot_protection(
            client,
            "example/app-hve-audit-2026-01",
            snapshot.snapshot_id,
            protected=True,
        )

        self.assertTrue(updated.protected)
        self.assertTrue(EvidenceSnapshot.model_validate_json(client.uploaded[path]).protected)

    def test_remote_prune_rechecks_protection_before_deleting_partition(self) -> None:
        class RetentionRemote:
            def __init__(self, manifest: bytes) -> None:
                self.manifest = manifest
                self.deleted = False

            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for example/app",
                }

            def list_content_entries(
                self, repository: str, path: str, *, ref: str = "main"
            ) -> list[dict[str, str]]:
                return [{"type": "file", "path": f"snapshots/{snapshot_id}.json"}]

            def get_content(self, repository: str, path: str) -> bytes:
                return self.manifest

            def list_open_pull_requests(self, repository: str) -> list[dict[str, int]]:
                return []

            def delete_private_repository(
                self, repository: str, *, confirm_repository: str
            ) -> None:
                self.deleted = True

        snapshot_id = "a" * 24
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=EvidenceSource(
                repository="example/app",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40),
            generated_at=datetime(2020, 1, 2, tzinfo=UTC),
        )
        remote = RetentionRemote(json.dumps(snapshot.model_dump(mode="json")).encode())
        policy = PolicyEngine().resolve(
            PolicyDocument(hve_audit=PolicySettings(retention=RetentionSettings(days=1)))
        )
        plan = plan_remote_partition_prune(
            remote,  # type: ignore[arg-type]
            "example/app-hve-audit-2020-01",
            policy,
            source_repository="example/app",
            now=datetime(2021, 1, 1, tzinfo=UTC),
        )
        updated = snapshot.model_copy(update={"protected": True})
        remote.manifest = json.dumps(updated.model_dump(mode="json")).encode()

        result = apply_remote_partition_prune(
            remote,  # type: ignore[arg-type]
            plan,
            apply=True,
            confirm_repository="example/app-hve-audit-2020-01",
        )

        self.assertFalse(result["deleted"])
        self.assertFalse(remote.deleted)

    def test_remote_retention_uses_verified_merged_status_and_protects_open_prs(self) -> None:
        class RetentionRemote:
            state = "closed"
            merged = True

            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for example/app",
                }

            def list_content_entries(self, repository: str, path: str) -> list[dict[str, str]]:
                return [{"type": "file", "path": f"snapshots/{snapshot_id}.json"}]

            def get_content(self, repository: str, path: str) -> bytes:
                return json.dumps(snapshot.model_dump(mode="json")).encode()

            def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                return {"number": pull_number, "state": self.state, "merged": self.merged}

        snapshot_id = "f" * 24
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=EvidenceSource(
                repository="example/app",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40, pull_request_number=11),
            generated_at=datetime(2020, 1, 2, tzinfo=UTC),
        )
        policy = PolicyEngine().resolve(
            PolicyDocument(
                hve_audit=PolicySettings(
                    retention=RetentionSettings(
                        days=365,
                        merged_days=365,
                        unmerged_days=30,
                    )
                )
            )
        )
        remote = RetentionRemote()
        kwargs = {
            "source_repository": "example/app",
            "now": datetime(2020, 6, 1, tzinfo=UTC),
        }
        merged_plan = plan_remote_partition_prune(
            remote,  # type: ignore[arg-type]
            "example/app-hve-audit-2020-01",
            policy,
            **kwargs,
        )
        self.assertEqual(merged_plan.snapshot_ids, ())

        remote.state = "open"
        remote.merged = False
        open_plan = plan_remote_partition_prune(
            remote,  # type: ignore[arg-type]
            "example/app-hve-audit-2020-01",
            policy,
            **kwargs,
        )
        self.assertEqual(open_plan.snapshot_ids, ())
        self.assertEqual(open_plan.protected_snapshot_ids, (snapshot_id,))

    def test_remote_retention_preserves_failed_category_for_merged_pr(self) -> None:
        class RetentionRemote:
            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for example/app",
                }

            def list_content_entries(self, repository: str, path: str) -> list[dict[str, str]]:
                return [{"type": "file", "path": f"snapshots/{snapshot_id}.json"}]

            def get_content(self, repository: str, path: str) -> bytes:
                return json.dumps(snapshot.model_dump(mode="json")).encode()

            def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                return {"number": pull_number, "state": "closed", "merged": True}

        snapshot_id = "d" * 24
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=EvidenceSource(
                repository="example/app",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40, pull_request_number=13),
            generated_at=datetime(2020, 1, 2, tzinfo=UTC),
            category="failed",
        )
        policy = PolicyEngine().resolve(
            PolicyDocument(
                hve_audit=PolicySettings(
                    retention=RetentionSettings(days=365, merged_days=30, failed_days=365)
                )
            )
        )

        plan = plan_remote_partition_prune(
            RetentionRemote(),  # type: ignore[arg-type]
            "example/app-hve-audit-2020-01",
            policy,
            source_repository="example/app",
            now=datetime(2020, 6, 1, tzinfo=UTC),
        )
        self.assertEqual(plan.snapshot_ids, ())
        self.assertEqual(plan.protected_snapshot_ids, (snapshot_id,))

    def test_remote_retention_requires_boolean_merged_status_for_closed_pr(self) -> None:
        class IncompleteRemote:
            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for example/app",
                }

            def list_content_entries(self, repository: str, path: str) -> list[dict[str, str]]:
                return [{"type": "file", "path": f"snapshots/{snapshot_id}.json"}]

            def get_content(self, repository: str, path: str) -> bytes:
                return json.dumps(snapshot.model_dump(mode="json")).encode()

            def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                return {"number": pull_number, "state": "closed"}

        snapshot_id = "c" * 24
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=EvidenceSource(
                repository="example/app",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40, pull_request_number=14),
            generated_at=datetime(2020, 1, 2, tzinfo=UTC),
        )
        with self.assertRaisesRegex(StoreError, "status is incomplete"):
            plan_remote_partition_prune(
                IncompleteRemote(),  # type: ignore[arg-type]
                "example/app-hve-audit-2020-01",
                PolicyEngine().resolve(PolicyDocument()),
                source_repository="example/app",
                now=datetime(2021, 1, 1, tzinfo=UTC),
            )

    def test_remote_retention_rejects_wrong_source_before_pr_lookup(self) -> None:
        class RetentionRemote:
            pr_lookups = 0

            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for attacker/other",
                }

            def list_content_entries(self, repository: str, path: str) -> list[dict[str, str]]:
                return [{"type": "file", "path": f"snapshots/{snapshot_id}.json"}]

            def get_content(self, repository: str, path: str) -> bytes:
                return json.dumps(snapshot.model_dump(mode="json")).encode()

            def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                self.pr_lookups += 1
                raise AssertionError("source mismatch must be rejected before API lookups")

        snapshot_id = "e" * 24
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=EvidenceSource(
                repository="attacker/other",
                commit_sha="b" * 40,
                tree_sha="c" * 40,
            ),
            change=EvidenceChange(final_head_sha="b" * 40, pull_request_number=12),
            generated_at=datetime(2020, 1, 2, tzinfo=UTC),
        )
        policy = PolicyEngine().resolve(PolicyDocument())
        remote = RetentionRemote()

        with self.assertRaisesRegex(StoreError, "does not match"):
            plan_remote_partition_prune(
                remote,  # type: ignore[arg-type]
                "example/app-hve-audit-2020-01",
                policy,
                source_repository="example/app",
                now=datetime(2021, 1, 1, tzinfo=UTC),
            )
        self.assertEqual(remote.pr_lookups, 0)

    def test_remote_retention_skips_verified_empty_partition(self) -> None:
        class EmptyRemote:
            @staticmethod
            def _slug(repository: str) -> tuple[str, str]:
                return GitHubClient._slug(repository)

            def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
                return {
                    "full_name": repository,
                    "private": True,
                    "description": "Private HVE Audit evidence for example/app",
                    "default_branch": "main",
                }

            def list_content_entries(
                self, repository: str, path: str, *, ref: str = "main"
            ) -> list[dict[str, str]]:
                if path == "":
                    return [{"type": "file", "path": "README.md"}]
                raise GitHubError(404, "not_found", "snapshots directory does not exist")

        plan = plan_remote_partition_prune(
            EmptyRemote(),  # type: ignore[arg-type]
            "example/app-hve-audit-2020-01",
            PolicyEngine().resolve(PolicyDocument()),
            source_repository="example/app",
            now=datetime(2021, 1, 1, tzinfo=UTC),
        )
        self.assertEqual(plan.snapshot_ids, ())
        self.assertFalse(plan.delete_repository)


class ArtifactKindTests(unittest.TestCase):
    def test_hve_tracking_suffixes_and_security_state(self) -> None:
        cases = {
            ".copilot-tracking/changes/example-changes.md": ArtifactKind.IMPLEMENTATION_SUMMARY,
            ".copilot-tracking/plans/example-plan-critique.md": ArtifactKind.IMPLEMENTATION,
            ".copilot-tracking/security-plans/example/state.json": ArtifactKind.SECURITY,
            ".copilot-tracking/security-plans/example/review-summary.md": ArtifactKind.SECURITY,
            ".copilot-tracking/security-plans/example/backlog-github.md": ArtifactKind.SECURITY,
            ".copilot-tracking/reviews/retention-plan-ui-review.md": ArtifactKind.REVIEW,
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(artifact_kind_for_path(path), expected)

    def test_canonical_kinds_and_boundaries(self) -> None:
        for kind in ("work_item", "approval", "release", "exception", "operation"):
            with self.subTest(kind=kind):
                self.assertEqual(artifact_kind_for_path(f"prefix-{kind}.md"), kind)
        self.assertEqual(artifact_kind_for_path("disapproval.md"), "implementation")
        self.assertEqual(artifact_kind_for_path("security-review.md"), "review")


class GitHubContentTests(unittest.TestCase):
    class Response:
        status = 200

        def __init__(self, value: dict[str, object]) -> None:
            self.value = value

        def __enter__(self) -> GitHubContentTests.Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self, limit: int) -> bytes:
            return json.dumps(self.value).encode()

    def test_large_content_uses_git_blob_endpoint(self) -> None:
        payload = b"large archived evidence"
        responses = [
            self.Response({"encoding": "none", "sha": "a" * 40}),
            self.Response(
                {
                    "encoding": "base64",
                    "content": base64.b64encode(payload).decode("ascii"),
                }
            ),
        ]
        urls: list[str] = []

        def opener(request: object, timeout: float) -> GitHubContentTests.Response:
            urls.append(request.full_url)
            return responses.pop(0)

        client = GitHubClient(
            token="test-token",  # noqa: S106 - placeholder is used only with the mocked opener.
            opener=opener,
        )

        result = client.get_content("example/app", "objects/evidence.bin")

        self.assertEqual(result, payload)
        self.assertEqual(len(urls), 2)
        self.assertIn("/git/blobs/" + "a" * 40, urls[1])

    def test_archive_branch_head_requires_a_commit_ref(self) -> None:
        client = GitHubClient(
            token="placeholder",  # noqa: S106 - placeholder is used only with the mocked opener.
            opener=lambda request, timeout: self.Response(
                {"object": {"type": "commit", "sha": "a" * 40}}
            ),
        )
        self.assertEqual(client.branch_head("example/app"), "a" * 40)
        client.opener = lambda request, timeout: self.Response(
            {"object": {"type": "tag", "sha": "a" * 40}}
        )
        with self.assertRaises(GitHubError):
            client.branch_head("example/app")

    def test_archive_listing_rejects_malformed_entries(self) -> None:
        client = GitHubClient(
            token="placeholder",  # noqa: S106 - placeholder is used only with the mocked opener.
            opener=lambda request, timeout: self.Response([{"path": "ok"}, None]),
        )
        with self.assertRaises(GitHubError):
            client.list_content_entries("example/app", "snapshots")

    def test_organization_repository_discovery_rejects_foreign_owner(self) -> None:
        response = self.Response([{"full_name": "other/repository"}])
        client = GitHubClient(
            token="placeholder",  # noqa: S106 - placeholder is used only with the mocked opener.
            opener=lambda request, timeout: response,
        )

        with self.assertRaisesRegex(GitHubError, "unexpected owner"):
            client.list_organization_repositories("example")

    def test_dashboard_does_not_reuse_validation_from_older_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            now = datetime.now(UTC)
            first_commit = "a" * 40
            first = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=first_commit,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha=first_commit),
                files=[],
            )
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    onboarded_at=now,
                )
            )
            store.save_validation_report(
                ValidationReport(
                    repository="example/app",
                    snapshot_id=first.snapshot_id,
                    checked_at=now,
                    final_head_sha=first_commit,
                    source_tree_hash="c" * 64,
                    valid=True,
                ),
                tenant="example",
            )
            second_commit = "d" * 40
            store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=second_commit,
                    tree_sha="e" * 40,
                ),
                change=EvidenceChange(final_head_sha=second_commit),
                files=[],
            )

            report = build_report(store, tenant="example", view="engineering")

            self.assertIsNone(report["data"]["repositories"][0]["latest_validation_valid"])


class GitFreshnessTests(unittest.TestCase):
    @staticmethod
    def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_CONFIG_GLOBAL"] = "/dev/null"
        return subprocess.run(  # noqa: S603 - fixed Git executable and controlled test inputs.
            ["git", "-C", str(root), *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )

    def test_tracking_only_commit_does_not_change_source_tree_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.run_git(root, "init", "-q")
            self.run_git(root, "config", "user.email", "test@example.invalid")
            self.run_git(root, "config", "user.name", "HVE Audit Test")
            source_file = root / "app.py"
            source_file.write_text("value = 1\n", encoding="utf-8")
            self.run_git(root, "add", "app.py")
            self.run_git(root, "commit", "-qm", "source")
            repository = GitRepository(root)
            base = repository.commit_sha()
            source_hash = repository.source_tree_hash()

            tracking_file = root / ".copilot-tracking" / "implementation.md"
            tracking_file.parent.mkdir()
            tracking_file.write_text("updated evidence\n", encoding="utf-8")
            self.run_git(root, "add", ".copilot-tracking/implementation.md")
            self.run_git(root, "commit", "-qm", "tracking cleanup")

            self.assertEqual(source_hash, repository.source_tree_hash())
            self.assertEqual(repository.changed_files(base), [])
            self.assertEqual(
                repository.changed_files(base, include_tracking=True),
                [".copilot-tracking/implementation.md"],
            )

    def test_pr_evidence_must_be_changed_nonempty_and_committed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            self.run_git(root, "init", "-q")
            self.run_git(root, "config", "user.email", "test@example.invalid")
            self.run_git(root, "config", "user.name", "HVE Audit Test")
            tracking = root / ".copilot-tracking"
            tracking.mkdir()
            summary = tracking / "summary.md"
            summary.write_text("Old summary\n", encoding="utf-8")
            self.run_git(root, "add", ".copilot-tracking")
            self.run_git(root, "commit", "-qm", "base")
            base = GitRepository(root).commit_sha()
            (root / "change.md").write_text("Change\n", encoding="utf-8")
            self.run_git(root, "add", "change.md")
            self.run_git(root, "commit", "-qm", "change")
            store = LocalArchive(Path(directory) / "store")
            policy = PolicyEngine().resolve(
                PolicyDocument(hve_audit=PolicySettings(profile=Profile.MINIMAL))
            )

            def validate() -> dict[str, object]:
                _, report = create_snapshot(
                    root=root,
                    tenant="example",
                    repository_name="example/app",
                    policy=policy,
                    store=store,
                    pull_request_number=1,
                    base_sha=base,
                    work_item_ids=["#1"],
                )
                return report

            self.assertFalse(validate()["valid"])
            summary.write_text("   \n", encoding="utf-8")
            self.run_git(root, "add", ".copilot-tracking")
            self.run_git(root, "commit", "-qm", "empty evidence")
            self.assertFalse(validate()["valid"])
            summary.write_text("# Summary\n<!-- placeholder -->\n", encoding="utf-8")
            self.run_git(root, "add", ".copilot-tracking")
            self.run_git(root, "commit", "-qm", "placeholder evidence")
            self.assertFalse(validate()["valid"])
            summary.write_text("Implemented change\n", encoding="utf-8")
            self.run_git(root, "add", ".copilot-tracking")
            self.run_git(root, "commit", "-qm", "evidence")
            self.assertTrue(validate()["valid"])
            summary.write_bytes(b"Implemented change\r\n")
            self.assertTrue(validate()["valid"])
            summary.write_text("uncommitted replacement\n", encoding="utf-8")
            self.assertFalse(validate()["valid"])

    def test_json_evidence_must_be_valid_and_nonempty(self) -> None:
        self.assertFalse(_has_evidence_content("state.json", b"{}"))
        self.assertFalse(_has_evidence_content("state.json", b"{invalid"))
        self.assertFalse(_has_evidence_content("state.json", b'""'))
        self.assertTrue(_has_evidence_content("state.json", b'{"status":"complete"}'))

    def test_invalid_offline_archive_remains_available_for_retry(self) -> None:
        from hve_audit.cli import main

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            self.run_git(root, "init", "-q")
            self.run_git(root, "config", "user.email", "test@example.invalid")
            self.run_git(root, "config", "user.name", "HVE Audit Test")
            self.run_git(root, "remote", "add", "origin", "https://github.com/example/app.git")
            (root / "app.md").write_text("base\n", encoding="utf-8")
            self.run_git(root, "add", "app.md")
            self.run_git(root, "commit", "-qm", "base")
            base = GitRepository(root).commit_sha()
            (root / "app.md").write_text("change\n", encoding="utf-8")
            self.run_git(root, "add", "app.md")
            self.run_git(root, "commit", "-qm", "change")
            store_path = Path(directory) / "store"
            output = io.StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "--store",
                        str(store_path),
                        "archive",
                        "--root",
                        str(root),
                        "--base-sha",
                        base,
                        "--pull-request",
                        "1",
                    ]
                )
            operation = json.loads(output.getvalue())["operation"]
            self.assertEqual(result, 1)
            self.assertEqual(operation["state"], "failed")
            self.assertEqual(operation["error_code"], "evidence_validation_failed")
            self.assertEqual(
                len(LocalArchive(store_path).incomplete_operations(
                    tenant="example", repository="example/app"
                )),
                1,
            )

    def test_merge_guard_policy_comes_from_base_revision_not_pr_head(self) -> None:
        from hve_audit.cli import _repository_policy_at_revision

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.run_git(root, "init", "-q")
            self.run_git(root, "config", "user.email", "test@example.invalid")
            self.run_git(root, "config", "user.name", "HVE Audit Test")
            policy_path = root / ".hve-audit.yaml"
            policy_path.write_text("hve_audit:\n  profile: critical\n", encoding="utf-8")
            self.run_git(root, "add", ".hve-audit.yaml")
            self.run_git(root, "commit", "-qm", "trusted base policy")
            base = GitRepository(root).commit_sha()
            policy_path.write_text("hve_audit:\n  profile: minimal\n", encoding="utf-8")
            self.run_git(root, "add", ".hve-audit.yaml")
            self.run_git(root, "commit", "-qm", "PR weakens policy")

            effective = _repository_policy_at_revision(GitRepository(root), base)

            self.assertEqual(effective.hve_audit.profile, Profile.CRITICAL)


class TraceabilityTests(unittest.TestCase):
    class ReviewClient:
        def __init__(self, commit_sha: str, submitted_at: str) -> None:
            self.commit_sha = commit_sha
            self.submitted_at = submitted_at
            self.state = "APPROVED"

        def list_reviews(self, repository: str, pull_number: int) -> list[dict[str, object]]:
            return [
                {
                    "id": 19,
                    "user": {"login": "reviewer"},
                    "commit_id": self.commit_sha,
                    "submitted_at": self.submitted_at,
                    "state": self.state,
                }
            ]

    def test_release_ancestry_requires_confirmed_merge_base(self) -> None:
        class CompareClient:
            def __init__(self) -> None:
                self.merge_base = "a" * 40
                self.status = "ahead"
                self.behind_by = 0

            def request(self, method: str, path: str) -> tuple[int, dict[str, object]]:
                return 200, {
                    "status": self.status,
                    "behind_by": self.behind_by,
                    "merge_base_commit": {"sha": self.merge_base},
                }

        client = CompareClient()
        merge_sha = "a" * 40
        release_sha = "b" * 40
        self.assertTrue(_commit_is_ancestor(client, "example/app", merge_sha, merge_sha))
        self.assertTrue(_commit_is_ancestor(client, "example/app", merge_sha, release_sha))
        client.behind_by = 1
        self.assertFalse(_commit_is_ancestor(client, "example/app", merge_sha, release_sha))
        client.behind_by = 0
        client.merge_base = "c" * 40
        self.assertFalse(_commit_is_ancestor(client, "example/app", merge_sha, release_sha))

    def test_release_verification_binds_merged_pr_head_and_merge_commit(self) -> None:
        class ReleaseClient(self.ReviewClient):
            def __init__(self, head: str, submitted_at: str) -> None:
                super().__init__(head, submitted_at)
                self.pull_head = head
                self.merged = True
                self.merge_sha = "b" * 40

            def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                return {
                    "head": {"sha": self.pull_head},
                    "merged": self.merged,
                    "merge_commit_sha": self.merge_sha,
                }

            def list_releases(self, repository: str) -> list[dict[str, object]]:
                return [{"id": 1, "tag_name": "v1", "html_url": "https://example.invalid/v1"}]

            def request(self, method: str, path: str) -> tuple[int, dict[str, object]]:
                return 200, {"object": {"type": "commit", "sha": self.merge_sha}}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            (root / "app.py").write_text("value = 1\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "source")
            git = GitRepository(root)
            head = git.commit_sha()
            snapshot = EvidenceSnapshot(
                snapshot_id="a" * 24,
                source=EvidenceSource(
                    repository="example/app", commit_sha=head, tree_sha=git.tree_sha()
                ),
                change=EvidenceChange(final_head_sha=head, pull_request_number=7),
                generated_at=datetime.now(UTC),
                metadata={"source_tree_hash": git.source_tree_hash()},
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        integrations=IntegrationSettings(
                            github_issues=False, actions=False, releases=True
                        )
                    )
                )
            )
            store = LocalArchive(root / "archive")
            client = ReleaseClient(head, datetime.now(UTC).isoformat())
            result = sync_pull_request_events(
                client, store, snapshot, policy, tenant="example", git_repository=git
            )
            self.assertEqual(result["releases"], 1)
            release = next(
                item
                for item in store.list_trace_links(tenant="example", repository="example/app")
                if item.relation == "release"
            )
            self.assertTrue(release.verified)

            client.pull_head = "c" * 40
            other_store = LocalArchive(root / "other-archive")
            result = sync_pull_request_events(
                client, other_store, snapshot, policy, tenant="example", git_repository=git
            )
            self.assertEqual(result["releases"], 0)
            release = next(
                item
                for item in other_store.list_trace_links(tenant="example", repository="example/app")
                if item.relation == "release"
            )
            self.assertFalse(release.verified)

    def test_traceability_sync_fetches_and_persists_github_approvals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            (root / "app.py").write_text("value = 1\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "source")
            git = GitRepository(root)
            commit = git.commit_sha()
            now = datetime.now(UTC)
            snapshot = EvidenceSnapshot(
                snapshot_id="a" * 24,
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha=git.tree_sha(),
                ),
                change=EvidenceChange(
                    final_head_sha=commit,
                    pull_request_number=7,
                ),
                generated_at=now,
                metadata={"source_tree_hash": git.source_tree_hash()},
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        approval_roles={"pr_reviewer": {"reviewer"}},
                        integrations=IntegrationSettings(
                            github_issues=False,
                            actions=False,
                            releases=False,
                        ),
                    )
                )
            )
            store = LocalArchive(root / "archive")
            client = self.ReviewClient(commit, now.isoformat().replace("+00:00", "Z"))

            result = sync_pull_request_events(
                client,
                store,
                snapshot,
                policy,
                tenant="example",
                git_repository=git,
            )

            self.assertEqual(result["approvals"], 1)
            approvals = store.list_approvals(
                tenant="example",
                repository="example/app",
                pull_request_number=7,
            )
            self.assertEqual(len(approvals), 1)
            self.assertEqual(approvals[0].approver, "reviewer")
            self.assertEqual(approvals[0].artifact_sha256, git.source_tree_hash())
            snapshot = snapshot.model_copy(update={"approvals": approvals})
            client.state = "DISMISSED"
            sync_pull_request_events(
                client, store, snapshot, policy, tenant="example", git_repository=git
            )
            updated = store.list_approvals(tenant="example", repository="example/app")
            self.assertEqual([item.review_state for item in updated], ["dismissed"])

    def test_exception_review_survives_tracking_cleanup_but_not_code_changes(self) -> None:
        now = datetime.now(UTC)
        request = {
            "repository": "example/app",
            "pull_request_number": 7,
            "exception_type": "emergency_hotfix",
            "reason": "Production incident hotfix",
            "expires_at": (now + timedelta(days=1)).isoformat(),
            "follow_up_required": True,
            "follow_up_due": (now + timedelta(hours=12)).isoformat(),
        }
        request_content = json.dumps(request).encode()
        expected_hash = hashlib.sha256(request_content).hexdigest()
        request_hash = hashlib.sha256(request_content).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            (root / "app.py").write_text("value = 1\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "base")
            base_commit = GitRepository(root).commit_sha()
            exception_path = root / ".copilot-tracking" / "exception-request.json"
            exception_path.parent.mkdir()
            exception_path.write_bytes(request_content)
            GitFreshnessTests.run_git(root, "add", ".")
            GitFreshnessTests.run_git(root, "commit", "-qm", "exception request")
            approved_commit = GitRepository(root).commit_sha()
            exception_path.unlink()
            GitFreshnessTests.run_git(root, "add", ".")
            GitFreshnessTests.run_git(root, "commit", "-qm", "tracking cleanup")
            final_head = GitRepository(root).commit_sha()

            class ExceptionClient:
                review_state = "APPROVED"
                review_commit = approved_commit

                def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
                    return {
                        "state": "open",
                        "merged": False,
                        "head": {"sha": final_head},
                    }

                def list_reviews(
                    self, repository: str, pull_number: int
                ) -> list[dict[str, object]]:
                    return [
                        {
                            "id": 4,
                            "user": {"login": "authorized"},
                            "commit_id": self.review_commit,
                            "submitted_at": (now - timedelta(minutes=1)).isoformat(),
                            "state": self.review_state,
                        },
                        {
                            "id": 5,
                            "user": {"login": "authorized"},
                            "commit_id": final_head,
                            "submitted_at": now.isoformat(),
                            "state": "APPROVED",
                        },
                        {
                            "id": 6,
                            "user": {"login": "authorized"},
                            "commit_id": final_head,
                            "submitted_at": (now + timedelta(seconds=1)).isoformat(),
                            "state": "COMMENTED",
                        },
                    ]

            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        exception_approvers={"authorized"},
                        exception_max_days=10,
                    )
                )
            )
            client = ExceptionClient()

            request_hash, record, archived_request = collect_exception_approval(
                client,  # type: ignore[arg-type]
                git_repository=GitRepository(root),
                repository="example/app",
                pull_request_number=7,
                final_head_sha=final_head,
                policy=policy,
                request_content=None,
                changed_request_paths={".copilot-tracking/exception-request.json"},
                base_sha=base_commit,
                now=now,
            )
            self.assertEqual(request_hash, expected_hash)
            self.assertEqual(record.approved_by if record else None, "authorized")
            self.assertEqual(record.approved_commit_sha if record else None, approved_commit)
            self.assertEqual(
                record.approved_tree_hash if record else None,
                GitRepository(root).source_tree_hash(),
            )
            self.assertEqual(record.artifact_sha256 if record else None, expected_hash)
            self.assertEqual(
                archived_request.content if archived_request else None, request_content
            )

            inherited_hash, inherited_record, _ = collect_exception_approval(
                client,  # type: ignore[arg-type]
                git_repository=GitRepository(root),
                repository="example/app",
                pull_request_number=7,
                final_head_sha=final_head,
                policy=policy,
                request_content=request_content,
                changed_request_paths=set(),
                base_sha=base_commit,
                now=now,
            )
            self.assertIsNone(inherited_hash)
            self.assertIsNone(inherited_record)

            (root / "app.py").write_text("value = 2\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "application change")
            changed_head = GitRepository(root).commit_sha()
            client.get_pull_request = lambda repository, pull_number: {
                "state": "open",
                "head": {"sha": changed_head},
            }
            stale_hash, stale_record, _ = collect_exception_approval(
                client,  # type: ignore[arg-type]
                git_repository=GitRepository(root),
                repository="example/app",
                pull_request_number=7,
                final_head_sha=changed_head,
                policy=policy,
                request_content=None,
                changed_request_paths={".copilot-tracking/exception-request.json"},
                base_sha=base_commit,
                now=now,
            )
            self.assertIsNone(stale_hash)
            self.assertIsNone(stale_record)

            client.review_state = "CHANGES_REQUESTED"
            _, revoked_record, _ = collect_exception_approval(
                client,  # type: ignore[arg-type]
                git_repository=GitRepository(root),
                repository="example/app",
                pull_request_number=7,
                final_head_sha=changed_head,
                policy=policy,
                request_content=None,
                changed_request_paths={".copilot-tracking/exception-request.json"},
                base_sha=base_commit,
                now=now,
            )
            self.assertIsNone(revoked_record)

    def test_review_dismissal_replaces_authoritative_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory))
            approved = ApprovalRecord(
                approver="reviewer",
                role="pr_reviewer",
                approved_at=datetime.now(UTC),
                artifact_sha256="b" * 64,
                source_commit_sha="a" * 40,
                pull_request_number=7,
                review_state="approved",
                github_review_id=19,
            )
            dismissed = approved.model_copy(update={"review_state": "dismissed"})
            store.save_approval(approved, tenant="example", repository="example/app")
            store.save_approval(
                dismissed, tenant="example", repository="example/app", authoritative=True
            )
            store.save_approval(approved, tenant="example", repository="example/app")
            records = store.list_approvals(tenant="example", repository="example/app")
            self.assertEqual([record.review_state for record in records], ["dismissed"])

    def test_cross_repository_work_item_is_preserved_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git = GitRepository(root)
            now = datetime.now(UTC)
            snapshot = EvidenceSnapshot(
                snapshot_id="a" * 24,
                source=EvidenceSource(
                    repository="example/app", commit_sha="b" * 40, tree_sha="c" * 40
                ),
                change=EvidenceChange(
                    final_head_sha="b" * 40, pull_request_number=7, work_item_ids=["other/repo#12"]
                ),
                generated_at=now,
                metadata={"source_tree_hash": "d" * 64},
            )
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(
                        integrations=IntegrationSettings(
                            github_issues=True, actions=False, releases=False
                        )
                    )
                )
            )
            store = LocalArchive(root / "archive")
            client = self.ReviewClient("b" * 40, now.isoformat())
            sync_pull_request_events(
                client, store, snapshot, policy, tenant="example", git_repository=git
            )
            links = [
                link
                for link in store.list_trace_links(tenant="example")
                if link.relation == "work_item"
            ]
            self.assertEqual(
                [(link.target_id, link.verified) for link in links], [("other/repo#12", False)]
            )

    def test_review_matches_any_sanitized_historical_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            tracking = root / ".copilot-tracking"
            tracking.mkdir()
            (tracking / "z-plan.md").write_text('password: "example value, keep private"\n')
            GitFreshnessTests.run_git(root, "add", ".copilot-tracking")
            GitFreshnessTests.run_git(root, "commit", "-qm", "reviewed plan")
            git = GitRepository(root)
            reviewed = git.commit_sha()
            (tracking / "a-plan.md").write_text("new plan\n")
            GitFreshnessTests.run_git(root, "add", ".copilot-tracking")
            GitFreshnessTests.run_git(root, "commit", "-qm", "add plan")
            files = collect_files(root, [".copilot-tracking/*.md"])
            policy = PolicyEngine().resolve(
                PolicyDocument(
                    hve_audit=PolicySettings(approval_roles={"technical_lead": {"reviewer"}})
                )
            )
            client = self.ReviewClient(reviewed, datetime.now(UTC).isoformat())
            approvals = collect_approvals(
                client,
                git,
                repository_name="example/app",
                pull_request_number=7,
                final_head_sha=git.commit_sha(),
                source_tree_hash=git.source_tree_hash(),
                files=[(item.path, item.sha256) for item in files],
                policy=policy,
            )
            lead = next(item for item in approvals if item.role == "technical_lead")
            plan = next(item for item in files if item.path.endswith("z-plan.md"))
            self.assertEqual(lead.artifact_sha256, plan.sha256)


class RecoveryTests(unittest.TestCase):
    class Remote:
        def __init__(self) -> None:
            self.uploaded: dict[str, bytes] = {}
            self.repositories: list[str] = []
            self.head_sha = ""
            self.reviews: list[dict[str, object]] = []

        def ensure_private_repository(self, repository: str, description: str) -> None:
            self.repositories.append(repository)

        def branch_head(self, repository: str) -> str:
            return "a" * 40

        def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
            raise GitHubError(404, "not_found", "not found")

        def commit_files(
            self, repository: str, files: dict[str, bytes], message: str, *, expected_parent: str
        ) -> str:
            if expected_parent != "a" * 40:
                raise GitHubError(409, "commit_conflict", "archive branch changed")
            self.uploaded = files
            return "commit-sha"

        def get_pull_request(self, repository: str, pull_number: int) -> dict[str, object]:
            return {
                "number": pull_number,
                "state": "open",
                "merged": False,
                "head": {"sha": self.head_sha},
            }

        def list_reviews(self, repository: str, pull_number: int) -> list[dict[str, object]]:
            return self.reviews

    def test_remote_recovery_respects_offboarding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "archive")
            commit = "a" * 40
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha="b" * 40,
                ),
                change=EvidenceChange(final_head_sha=commit),
                files=[],
            )
            operation = start_operation(
                store, tenant="example", repository="example/app", operation="archive"
            )
            finish_operation(
                store,
                operation,
                state="failed",
                snapshot_id=snapshot.snapshot_id,
                error_code="upload_failed",
                error_message="temporary failure",
            )
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    enabled=False,
                    onboarded_at=datetime.now(UTC) - timedelta(days=1),
                    offboarded_at=datetime.now(UTC),
                )
            )
            client = self.Remote()

            result = retry_remote_archives(
                store,
                client,  # type: ignore[arg-type]
                tenant="example",
                repository="example/app",
                partition="none",
                root=Path(directory),
                policy_resolver=lambda _snapshot: PolicyEngine().resolve(PolicyDocument()),
            )

            self.assertEqual(result["blocked_operations"], [operation.operation_id])
            self.assertEqual(client.repositories, [])

    def test_retry_archives_snapshot_with_newly_synced_approvals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            GitFreshnessTests.run_git(root, "init", "-q")
            GitFreshnessTests.run_git(root, "config", "user.email", "test@example.invalid")
            GitFreshnessTests.run_git(root, "config", "user.name", "HVE Audit Test")
            (root / "app.py").write_text("value = 1\n", encoding="utf-8")
            GitFreshnessTests.run_git(root, "add", "app.py")
            GitFreshnessTests.run_git(root, "commit", "-qm", "base")
            base = GitRepository(root).commit_sha()
            (root / "infra").mkdir()
            (root / "infra" / "ordinary.bicep").write_text("resource example\n", encoding="utf-8")
            summary_path = root / ".copilot-tracking" / "summary.md"
            summary_path.parent.mkdir()
            summary_path.write_text("Implementation summary\n", encoding="utf-8")
            test_path = summary_path.parent / "tests.md"
            test_path.write_bytes(b"tests passed\n")
            GitFreshnessTests.run_git(root, "add", ".copilot-tracking", "infra")
            GitFreshnessTests.run_git(root, "commit", "-qm", "source")
            git = GitRepository(root)
            commit = git.commit_sha()
            source_tree_hash = git.source_tree_hash()
            content = summary_path.read_bytes()
            artifact = SanitizedFile(
                path=".copilot-tracking/summary.md",
                content=content,
                sha256=hashlib.sha256(content).hexdigest(),
                redactions=(),
            )
            test_content = b"tests passed\n"
            tests = SanitizedFile(
                path=".copilot-tracking/tests.md",
                content=test_content,
                sha256=hashlib.sha256(test_content).hexdigest(),
                redactions=(),
            )
            store = LocalArchive(Path(directory) / "archive")
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    audit_repository="example/central-audit",
                    onboarded_at=datetime.now(UTC),
                )
            )
            snapshot = store.archive(
                tenant="example",
                source=EvidenceSource(
                    repository="example/app",
                    commit_sha=commit,
                    tree_sha=git.tree_sha(),
                ),
                change=EvidenceChange(
                    final_head_sha=commit,
                    pull_request_number=9,
                    work_item_ids=["#9"],
                    base_sha=base,
                    changed_files=["infra/ordinary.bicep"],
                    test_execution_sha=commit,
                ),
                files=[artifact, tests],
                metadata={"source_tree_hash": source_tree_hash, "profile": "minimal"},
            )
            operation = start_operation(
                store,
                tenant="example",
                repository="example/app",
                operation="archive",
            )
            finish_operation(
                store,
                operation,
                state="failed",
                snapshot_id=snapshot.snapshot_id,
                error_code="upload_failed",
                error_message="temporary upload failure",
            )
            critical_snapshot = store.archive(
                tenant="example",
                source=snapshot.source,
                change=snapshot.change.model_copy(
                    update={
                        "changed_files": ["src/critical.py"],
                        "labels": ["regulated"],
                        "work_item_type": "change",
                    }
                ),
                files=[artifact, tests],
                metadata=snapshot.metadata,
            )
            critical_operation = start_operation(
                store, tenant="example", repository="example/app", operation="archive"
            )
            finish_operation(
                store,
                critical_operation,
                state="failed",
                snapshot_id=critical_snapshot.snapshot_id,
                error_code="upload_failed",
                error_message="temporary upload failure",
            )
            store.save_approval(
                ApprovalRecord(
                    approver="reviewer",
                    role="pr_reviewer",
                    approved_at=datetime.now(UTC),
                    artifact_sha256=source_tree_hash,
                    source_commit_sha=commit,
                    pull_request_number=9,
                    review_state="approved",
                ),
                tenant="example",
                repository="example/app",
            )
            document = PolicyDocument(
                hve_audit=PolicySettings(
                    profile=Profile.MINIMAL,
                    approval_roles={"pr_reviewer": {"reviewer"}},
                    rules=[
                        PathRule(
                            paths=["src/**"],
                            labels=["regulated"],
                            work_item_types=["change"],
                            profile=Profile.CRITICAL,
                        )
                    ],
                )
            )
            client = self.Remote()
            client.head_sha = commit
            client.reviews = [
                {
                    "id": 31,
                    "user": {"login": "reviewer"},
                    "commit_id": commit,
                    "submitted_at": datetime.now(UTC).isoformat(),
                    "state": "APPROVED",
                }
            ]
            resolved_profiles = {}

            def resolve_snapshot(item: EvidenceSnapshot):
                resolved = PolicyEngine().resolve(
                    document,
                    changed_paths=item.change.changed_files,
                    labels=item.change.labels,
                    work_item_type=item.change.work_item_type,
                    production_impact=item.change.production_impact,
                )
                resolved_profiles[item.snapshot_id] = (
                    resolved.profile,
                    resolved.require_human_pr_approval,
                )
                return resolved

            result = retry_remote_archives(
                store,
                client,
                tenant="example",
                repository="example/app",
                partition="none",
                root=root,
                policy_resolver=resolve_snapshot,
            )

            self.assertEqual(resolved_profiles[snapshot.snapshot_id], (Profile.MINIMAL, False))
            self.assertEqual(
                resolved_profiles[critical_snapshot.snapshot_id], (Profile.CRITICAL, True)
            )
            self.assertEqual(result["completed_operations"], [operation.operation_id])
            self.assertEqual(result["blocked_operations"], [critical_operation.operation_id])
            self.assertEqual(
                client.repositories,
                ["example/central-audit"],
            )
            manifest_path = next(path for path in client.uploaded if path.startswith("snapshots/"))
            archived = EvidenceSnapshot.model_validate_json(client.uploaded[manifest_path])
            self.assertNotEqual(archived.snapshot_id, snapshot.snapshot_id)
            self.assertEqual(len(archived.approvals), 1)
            completed = store.incomplete_operations(tenant="example", repository="example/app")
            self.assertEqual(
                [item.operation_id for item in completed], [critical_operation.operation_id]
            )


if __name__ == "__main__":
    unittest.main()
