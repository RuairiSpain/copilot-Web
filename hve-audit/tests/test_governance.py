from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hve_audit.archive import (
    audit_repository_name,
    create_snapshot,
    finish_operation,
    push_snapshot,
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
)
from hve_audit.storage import LocalArchive, StoreError, artifact_kind_for_path
from hve_audit.traceability import (
    _parse_exception_request,
    collect_approvals,
    collect_exception_approval,
    sync_pull_request_events,
)
from hve_audit.validation import _authorized_approval, _valid_exception, validate_snapshot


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

    def test_allowed_repository_profile_override_is_applied(self) -> None:
        organization = PolicyDocument(
            organization="example",
            hve_audit=PolicySettings(profile=Profile.STANDARD),
            allowed_repo_overrides={"profile"},
        )
        repository = PolicyDocument(hve_audit=PolicySettings(profile=Profile.MINIMAL))

        result = PolicyEngine().resolve(organization, repository=repository)

        self.assertEqual(result.profile, Profile.MINIMAL)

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

        def get_content(self, repository: str, path: str) -> bytes:
            if path in self.uploaded:
                return self.uploaded[path]
            if path.startswith("snapshots/"):
                return self.manifest
            if self.object_content is not None:
                return self.object_content
            raise GitHubError(404, "not_found", "not found")

        def commit_files(self, repository: str, files: dict[str, bytes], message: str) -> str:
            self.uploaded = files
            return "commit-sha"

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

        def get_content(self, repository: str, path: str) -> bytes:
            raise GitHubError(404, "not_found", "not found")

        def commit_files(self, repository: str, files: dict[str, bytes], message: str) -> str:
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
            GitFreshnessTests.run_git(root, "add", ".copilot-tracking/summary.md", "infra")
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
