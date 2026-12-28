from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

from hve_audit.archive import push_snapshot
from hve_audit.dashboard import render_dashboard
from hve_audit.git import GitRepository
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.index import import_audit_repository
from hve_audit.models import (
    EvidenceChange,
    EvidenceSnapshot,
    EvidenceSource,
    ExceptionRecord,
    ExceptionType,
    PolicyDocument,
    ValidationFinding,
    ValidationReport,
)
from hve_audit.policy import PolicyEngine
from hve_audit.reporting import build_report
from hve_audit.security import EvidenceSecurityError, SanitizedFile
from hve_audit.storage import LocalArchive, StoreError
from hve_audit.validation import validate_snapshot


class ArchiveClient:
    _slug = staticmethod(GitHubClient._slug)
    ref = "a" * 40

    def __init__(self, snapshot: EvidenceSnapshot, content: bytes) -> None:
        self.source = "example/app"
        self.manifest_path = f"snapshots/{snapshot.snapshot_id}.json"
        artifact = snapshot.artifacts[0]
        self.object_path = f"objects/sha256/{artifact.sha256[:2]}/{artifact.sha256}"
        self.files = {
            self.manifest_path: snapshot.model_dump_json().encode(),
            self.object_path: content,
        }
        self.entries = [{"type": "file", "path": self.manifest_path}]
        self.refs: list[str] = []

    def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
        return {"description": f"Private HVE Audit evidence for {self.source}"}

    def branch_head(self, repository: str) -> str:
        return self.ref

    def list_content_entries(
        self, repository: str, path: str, *, ref: str
    ) -> list[dict[str, str]]:
        self.refs.append(ref)
        if path == "snapshots":
            return self.entries
        entries = [
            {"type": "file", "path": name}
            for name in self.files
            if name.startswith(path + "/") and "/" not in name[len(path) + 1 :]
        ]
        if not entries:
            raise GitHubError(404, "not_found", "directory unavailable")
        return entries

    def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
        self.refs.append(ref)
        if path not in self.files:
            raise GitHubError(404, "not_found", "object unavailable")
        return self.files[path]

    def ensure_private_repository(self, repository: str, description: str) -> None:
        pass

    def commit_files(
        self, repository: str, files: dict[str, bytes], message: str, *, expected_parent: str
    ) -> str:
        if expected_parent != self.ref:
            raise GitHubError(409, "conflict", "branch changed")
        self.files.update(files)
        return "d" * 40


class IndexRebuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.origin = LocalArchive(root / "origin")
        self.target = LocalArchive(root / "target")
        content = b"Reviewed implementation evidence for rebuilding."
        digest = hashlib.sha256(content).hexdigest()
        source = EvidenceSource(repository="example/app", commit_sha="b" * 40, tree_sha="c" * 40)
        self.snapshot = self.origin.archive(
            tenant="example",
            source=source,
            change=EvidenceChange(final_head_sha=source.commit_sha),
            metadata={"source_tree_hash": "d" * 64},
            files=[
                SanitizedFile(
                    path=".copilot-tracking/summary.md",
                    content=content,
                    sha256=digest,
                    redactions=(),
                )
            ],
        )
        self.client = ArchiveClient(self.snapshot, content)

    def test_published_validation_is_imported_only_as_an_unverified_claim(self) -> None:
        report = ValidationReport(
            repository="example/app",
            snapshot_id=self.snapshot.snapshot_id,
            checked_at=datetime.now(UTC),
            final_head_sha=self.snapshot.source.commit_sha,
            source_tree_hash=self.snapshot.metadata["source_tree_hash"],
            valid=True,
        )
        self.origin.save_validation_report(report, tenant="example")
        push_snapshot(self.snapshot, self.origin, self.client, partition="none")
        self.assertEqual(
            push_snapshot(self.snapshot, self.origin, self.client, partition="none")[1],
            "already-archived",
        )
        result = import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(result["historical_validation_claims_seen"], 1)
        audit = build_report(self.target, tenant="example", view="audit")
        claim = audit["data"]["historical_validation_claims"][0]
        self.assertEqual(claim["snapshot_id"], self.snapshot.snapshot_id)
        self.assertEqual(claim["trust"], "unverified")
        self.assertTrue(claim["reported_valid"])
        self.assertEqual(self.target.list_validation_reports(tenant="example"), [])
        self.assertIsNone(
            build_report(self.target, tenant="example", view="engineering")["data"][
                "repositories"
            ][0]["latest_validation_valid"]
        )
        import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(len(self.target.list_historical_validation_claims(tenant="example")), 1)
        self.client.ref = "e" * 40
        import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(len(self.target.list_historical_validation_claims(tenant="example")), 1)
        report_path = next(
            name for name in self.client.files if name.startswith("validation-reports/")
        )
        self.client.files[report_path] = b"corrupt"
        with self.assertRaisesRegex(StoreError, "remote validation report failed"):
            push_snapshot(self.snapshot, self.origin, self.client, partition="none")

    def test_tampered_or_mismatched_validation_claim_is_rejected(self) -> None:
        report = ValidationReport(
            repository="example/other",
            snapshot_id=self.snapshot.snapshot_id,
            checked_at=datetime.now(UTC),
            final_head_sha=self.snapshot.source.commit_sha,
            source_tree_hash=self.snapshot.metadata["source_tree_hash"],
            valid=True,
        )
        content = report.model_dump_json().encode()
        path = (
            f"validation-reports/{self.snapshot.snapshot_id}/"
            f"{hashlib.sha256(content).hexdigest()}.json"
        )
        self.client.files[path] = b"tampered"
        with self.assertRaisesRegex(StoreError, "integrity"):
            import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.client.files[path] = content
        with self.assertRaisesRegex(StoreError, "does not match"):
            import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(self.target.list_validation_reports(tenant="example"), [])
        self.assertEqual(self.target.list_historical_validation_claims(tenant="example"), [])
        audit = build_report(self.target, tenant="example", view="audit")
        self.assertEqual(audit["data_completeness"]["status"], "partial")

    def test_validation_reports_are_scanned_before_publication_and_import(self) -> None:
        fake_token = "xoxb-" + "123456789012-123456789012-" + "abcdefghijklmnopqrstuvwx"
        report = ValidationReport(
            repository="example/app",
            snapshot_id=self.snapshot.snapshot_id,
            checked_at=datetime.now(UTC),
            final_head_sha=self.snapshot.source.commit_sha,
            source_tree_hash=self.snapshot.metadata["source_tree_hash"],
            valid=False,
            findings=[ValidationFinding(code="test", message=fake_token)],
        )
        self.origin.save_validation_report(report, tenant="example")
        with self.assertRaises(EvidenceSecurityError):
            push_snapshot(self.snapshot, self.origin, self.client, partition="none")
        self.assertEqual(len(self.client.files), 2)

        content = report.model_dump_json().encode()
        path = (
            f"validation-reports/{self.snapshot.snapshot_id}/"
            f"{hashlib.sha256(content).hexdigest()}.json"
        )
        self.client.files[path] = content
        with self.assertRaises(EvidenceSecurityError):
            import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(self.target.list_historical_validation_claims(tenant="example"), [])

    def test_import_restores_search_and_reporting_without_fabricating_registration(self) -> None:
        result = import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(result["imported"], 1)
        self.assertTrue(all(ref == self.client.ref for ref in self.client.refs))
        restored = self.target.get_snapshot(
            self.snapshot.snapshot_id, tenant="example", repository="example/app"
        )
        self.assertEqual(restored, self.snapshot)
        self.assertTrue(self.target.is_remote_imported_snapshot(self.snapshot.snapshot_id))
        self.assertFalse(self.origin.is_remote_imported_snapshot(self.snapshot.snapshot_id))
        repository = Mock(spec=GitRepository)
        repository.commit_sha.return_value = self.snapshot.source.commit_sha
        repository.source_tree_hash.return_value = "c" * 64
        validation = validate_snapshot(
            restored,
            PolicyEngine().resolve(PolicyDocument()),
            repository,
            self.target,
            expected_repository="example/app",
        )
        self.assertFalse(validation.valid)
        self.assertIn("snapshot_unverified_origin", {item.code for item in validation.findings})
        self.assertEqual(len(self.target.search("rebuilding", tenant="example")), 1)
        report = build_report(self.target, tenant="example", view="audit")
        self.assertEqual(len(report["data"]["snapshots"]), 1)
        self.assertEqual(report["unregistered_repositories_with_evidence"], 1)
        self.assertEqual(report["data_completeness"]["status"], "partial")
        engineering = build_report(self.target, tenant="example", view="engineering")
        self.assertIsNone(engineering["data"]["repositories"][0]["enabled"])
        self.assertIsNone(engineering["data"]["repositories"][0]["latest_validation_valid"])
        executive = build_report(self.target, tenant="example", view="executive")
        self.assertIsNone(executive["data"]["open_security_findings"])
        self.assertIn("Unavailable", render_dashboard({"executive": executive}))
        self.assertEqual(
            import_audit_repository(self.target, self.client, "example/app-hve-audit")[
                "already_present"
            ],
            1,
        )

    def test_integrity_and_source_mismatches_fail_closed(self) -> None:
        original = self.client.files[self.client.manifest_path]
        cases = [
            ("object", lambda: self.client.files.update({self.client.object_path: b"tampered"})),
            ("identity", lambda: self._change_manifest_metadata()),
            ("source", lambda: setattr(self.client, "source", "example/other")),
            ("listing", lambda: self.client.entries.append({"type": "dir", "path": "snapshots/x"})),
        ]
        for name, mutate in cases:
            with self.subTest(case=name):
                self.client.files[self.client.manifest_path] = original
                self.client.files[self.client.object_path] = self.origin.get_object(
                    self.snapshot.artifacts[0].sha256
                )
                self.client.source = "example/app"
                self.client.entries = [{"type": "file", "path": self.client.manifest_path}]
                mutate()
                with self.assertRaises(StoreError):
                    import_audit_repository(self.target, self.client, "example/app-hve-audit")
                self.assertEqual(self.target.list_snapshots(tenant="example"), [])

    def _change_manifest_metadata(self) -> None:
        data = json.loads(self.client.files[self.client.manifest_path])
        data["metadata"]["changed"] = "value"
        self.client.files[self.client.manifest_path] = json.dumps(data).encode()

    def test_reimport_preserves_and_strengthens_local_protection(self) -> None:
        import_audit_repository(self.target, self.client, "example/app-hve-audit")
        protected = self.snapshot.model_copy(update={"protected": True})
        self.client.files[self.client.manifest_path] = protected.model_dump_json().encode()
        import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.client.files[self.client.manifest_path] = self.snapshot.model_dump_json().encode()
        import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertTrue(
            self.target.get_snapshot(
                self.snapshot.snapshot_id, tenant="example", repository="example/app"
            ).protected
        )

    def test_empty_archive_does_not_imply_complete_reporting(self) -> None:
        self.client.entries = []
        result = import_audit_repository(self.target, self.client, "example/app-hve-audit")
        self.assertEqual(result["imported"], 0)
        report = build_report(self.target, tenant="example", view="executive")
        self.assertEqual(report["data_completeness"]["status"], "partial")
        self.assertIsNone(report["data"]["repositories_governed"])

    def test_import_recovers_embedded_exception_but_marks_totals_incomplete(self) -> None:
        now = datetime.now(UTC)
        exception = ExceptionRecord(
            exception_id="d" * 24,
            repository="example/app",
            pull_request_number=7,
            exception_type=ExceptionType.OTHER,
            reason="Emergency remediation",
            approved_by="reviewer",
            approved_at=now,
            expires_at=now + timedelta(days=1),
        )
        content = self.origin.get_object(self.snapshot.artifacts[0].sha256)
        snapshot = self.origin.archive(
            tenant="example",
            source=self.snapshot.source,
            change=EvidenceChange(
                final_head_sha=self.snapshot.source.commit_sha, pull_request_number=7
            ),
            files=[
                SanitizedFile(
                    path=self.snapshot.artifacts[0].path,
                    content=content,
                    sha256=self.snapshot.artifacts[0].sha256,
                    redactions=(),
                )
            ],
            exception=exception,
        )
        client = ArchiveClient(snapshot, content)
        import_audit_repository(self.target, client, "example/app-hve-audit")
        self.assertEqual(
            self.target.list_exceptions(tenant="example", repository="example/app"), [exception]
        )
        compliance = build_report(self.target, tenant="example", view="compliance")
        self.assertEqual(compliance["data"]["known_active_exceptions"], 1)
        self.assertIsNone(compliance["data"]["active_exceptions"])
        self.assertIsNone(compliance["data"]["protected_snapshots"])
        self.assertIsNone(compliance["data"]["critical_snapshots_with_approvals"])
        storage = build_report(self.target, tenant="example", view="storage")
        self.assertIsNone(storage["data"]["total_bytes"])
        self.assertGreater(storage["data"]["known_local_object_bytes"], 0)

