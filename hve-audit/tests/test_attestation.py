from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hve_audit.attestation import sign_remote_snapshot, verify_remote_snapshot
from hve_audit.cli import main
from hve_audit.github import GitHubClient, GitHubError
from hve_audit.index import import_audit_repository
from hve_audit.models import EvidenceChange, EvidenceSnapshot, EvidenceSource
from hve_audit.security import SanitizedFile
from hve_audit.storage import LocalArchive, StoreError


class ArchiveClient:
    _slug = staticmethod(GitHubClient._slug)

    def __init__(self, snapshot: EvidenceSnapshot, artifact: bytes) -> None:
        self.ref = "a" * 40
        self.snapshot_id = snapshot.snapshot_id
        digest = hashlib.sha256(artifact).hexdigest()
        self.manifest_path = f"snapshots/{self.snapshot_id}.json"
        self.object_path = f"objects/sha256/{digest[:2]}/{digest}"
        self.files = {
            self.manifest_path: snapshot.model_dump_json().encode(),
            self.object_path: artifact,
        }
        self.reads: list[tuple[str, str]] = []

    def branch_head(self, repository: str) -> str:
        return self.ref

    def verify_private_audit_repository(self, repository: str) -> dict[str, object]:
        return {"description": "Private HVE Audit evidence for example/app"}

    def list_content_entries(self, repository: str, path: str, *, ref: str) -> list[dict[str, str]]:
        self.reads.append((path, ref))
        if path != "snapshots":
            raise GitHubError(404, "not_found", "archive directory unavailable")
        return [{"type": "file", "path": self.manifest_path}]

    def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
        self.reads.append((path, ref))
        if path not in self.files:
            raise GitHubError(404, "not_found", "archive object unavailable")
        return self.files[path]

    def commit_files(
        self, repository: str, files: dict[str, bytes], message: str, *, expected_parent: str
    ) -> str:
        if self.ref != expected_parent:
            raise GitHubError(409, "commit_conflict", "archive branch changed")
        self.files.update(files)
        self.ref = "b" * 40
        return self.ref


class AttestationTests(unittest.TestCase):
    def generate_keys(self, root: Path) -> tuple[Path, Path]:
        private_key = root / "private.pem"
        public_key = root / "public.pem"
        env = {
            key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ
        }
        subprocess.run(  # noqa: S603 - fixed OpenSSL executable and test paths.
            ["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(private_key)],  # noqa: S607
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        os.chmod(private_key, 0o600)
        subprocess.run(  # noqa: S603 - fixed OpenSSL executable and test paths.
            [  # noqa: S607
                "openssl",
                "pkey",
                "-in",
                str(private_key),
                "-pubout",
                "-out",
                str(public_key),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        return private_key, public_key

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.private_key, self.public_key = self.generate_keys(root)
        store = LocalArchive(root / "store")
        content = b"Reviewed implementation evidence."
        source = EvidenceSource(repository="example/app", commit_sha="b" * 40, tree_sha="c" * 40)
        snapshot = store.archive(
            tenant="example",
            source=source,
            change=EvidenceChange(final_head_sha=source.commit_sha),
            files=[
                SanitizedFile(
                    path=".copilot-tracking/changes/task-changes.md",
                    content=content,
                    sha256=hashlib.sha256(content).hexdigest(),
                    redactions=(),
                )
            ],
        )
        self.client = ArchiveClient(snapshot, content)

    def test_sign_verify_and_idempotent_resign(self) -> None:
        result = sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        self.assertTrue(result["created"])
        self.assertTrue(all(ref == "a" * 40 for _, ref in self.client.reads[:3]))
        self.assertTrue(all(ref == "b" * 40 for _, ref in self.client.reads[3:]))
        self.client.reads.clear()
        verified = verify_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            public_key=self.public_key,
        )
        self.assertTrue(verified["signature_valid"])
        self.assertTrue(all(ref == "b" * 40 for _, ref in self.client.reads))
        self.assertEqual(verified["key_id"], result["key_id"])
        repeated = sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        self.assertFalse(repeated["created"])

    def test_tampering_and_cross_repository_replay_fail(self) -> None:
        sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        signature_path = next(path for path in self.client.files if path.startswith("signatures/"))
        original_signature = self.client.files[signature_path]
        data = json.loads(original_signature)
        data["signature"] = base64.b64encode(b"x" * 64).decode()
        self.client.files[signature_path] = json.dumps(data).encode()
        with self.assertRaises(StoreError):
            verify_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                public_key=self.public_key,
            )
        self.client.files[signature_path] = original_signature
        with self.assertRaises(StoreError):
            verify_remote_snapshot(
                self.client,
                "example/other-hve-audit",
                self.client.snapshot_id,
                public_key=self.public_key,
            )
        self.client.files[self.client.object_path] = b"tampered object"
        with self.assertRaises(StoreError):
            verify_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                public_key=self.public_key,
            )

    def test_private_key_permissions_and_missing_signature_fail_closed(self) -> None:
        with self.assertRaises(StoreError):
            verify_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                public_key=self.public_key,
            )
        if os.name != "nt":
            os.chmod(self.private_key, 0o644)
            with self.assertRaises(StoreError):
                sign_remote_snapshot(
                    self.client,
                    "example/app-hve-audit",
                    self.client.snapshot_id,
                    private_key=self.private_key,
                )

    def test_cli_sign_and_verify_without_local_store(self) -> None:
        args = [
            self.client.snapshot_id,
            "--audit-repository",
            "example/app-hve-audit",
            "--key",
        ]
        with (
            patch("hve_audit.cli.GitHubClient", return_value=self.client),
            patch("hve_audit.cli._local_store", side_effect=AssertionError("unexpected store")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(["attest", "sign", *args, str(self.private_key)]), 0)
            self.assertEqual(main(["attest", "verify", *args, str(self.public_key)]), 0)

    def test_wrong_public_key_is_rejected(self) -> None:
        sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        with tempfile.TemporaryDirectory() as directory:
            _, public_key = self.generate_keys(Path(directory))
            with self.assertRaises(StoreError):
                verify_remote_snapshot(
                    self.client,
                    "example/app-hve-audit",
                    self.client.snapshot_id,
                    public_key=public_key,
                )

    def test_signed_index_import_requires_trusted_key_and_remains_historical(self) -> None:
        target = LocalArchive(Path(self.temp.name) / "target")
        with self.assertRaises(StoreError):
            import_audit_repository(
                target,
                self.client,
                "example/app-hve-audit",
                trusted_signing_key=self.public_key,
            )
        self.assertEqual(target.list_snapshots(tenant="example"), [])
        sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        self.client.reads.clear()
        result = import_audit_repository(
            target,
            self.client,
            "example/app-hve-audit",
            trusted_signing_key=self.public_key,
        )
        self.assertEqual(result["imported"], 1)
        self.assertTrue(result["signature_verification_required"])
        self.assertTrue(all(ref == self.client.ref for _, ref in self.client.reads))
        self.assertTrue(target.is_remote_imported_snapshot(self.client.snapshot_id))
        with (
            patch("hve_audit.cli.GitHubClient", return_value=self.client),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(
                main(
                    [
                        "--store",
                        str(Path(self.temp.name) / "target"),
                        "index",
                        "rebuild",
                        "--audit-repository",
                        "example/app-hve-audit",
                        "--trusted-signing-key",
                        str(self.public_key),
                    ]
                ),
                0,
            )
        self.assertTrue(
            json.loads(output.getvalue())["results"][0]["signature_verification_required"]
        )

    def test_manifest_changes_and_publication_races_fail_closed(self) -> None:
        sign_remote_snapshot(
            self.client,
            "example/app-hve-audit",
            self.client.snapshot_id,
            private_key=self.private_key,
        )
        self.client.files[self.client.manifest_path] += b" "
        with self.assertRaises(StoreError):
            verify_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                public_key=self.public_key,
            )
        self.client.files[self.client.manifest_path] = self.client.files[
            self.client.manifest_path
        ].rstrip()
        signature_path = next(path for path in self.client.files if path.startswith("signatures/"))
        self.client.files[signature_path] = b"conflicting signature"
        with self.assertRaises(StoreError):
            sign_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                private_key=self.private_key,
            )
        del self.client.files[signature_path]
        original_commit = self.client.commit_files

        def racing_commit(
            repository: str, files: dict[str, bytes], message: str, *, expected_parent: str
        ) -> str:
            self.client.ref = "c" * 40
            return original_commit(repository, files, message, expected_parent=expected_parent)

        self.client.commit_files = racing_commit
        with self.assertRaises(GitHubError):
            sign_remote_snapshot(
                self.client,
                "example/app-hve-audit",
                self.client.snapshot_id,
                private_key=self.private_key,
            )


class CommitRaceTests(unittest.TestCase):
    def test_malformed_repository_identity_fails_cleanly(self) -> None:
        client = GitHubClient(token="test-token")  # noqa: S106 - non-secret test placeholder.
        with (
            patch.object(client, "request", return_value=(200, {"full_name": None})),
            self.assertRaises(GitHubError),
        ):
            client.verify_private_audit_repository("example/archive")

    def test_expected_parent_is_checked_on_initial_read_and_retry(self) -> None:
        original, changed = "a" * 40, "b" * 40
        client = GitHubClient(token="test-token")  # noqa: S106 - non-secret test placeholder.
        for responses in (
            [(201, {"sha": "blob"}), (200, {"object": {"sha": changed}})],
            [
                (201, {"sha": "blob"}),
                (200, {"object": {"sha": original}}),
                (200, {"tree": {"sha": "tree"}}),
                (201, {"sha": "new-tree"}),
                (201, {"sha": "commit"}),
                GitHubError(422, "conflict", "branch advanced"),
                (200, {"object": {"sha": changed}}),
            ],
        ):
            with (
                self.subTest(responses=len(responses)),
                patch.object(client, "request", side_effect=responses) as request,
            ):
                with self.assertRaises(GitHubError) as error:
                    client.commit_files(
                        "example/archive", {"signature": b"data"}, "sign", expected_parent=original
                    )
                self.assertEqual(error.exception.status, 409)
                self.assertFalse(
                    any(call.args[1].endswith("/git/refs") for call in request.call_args_list)
                )
