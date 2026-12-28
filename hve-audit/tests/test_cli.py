from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from hve_audit.cli import main
from hve_audit.github import GitHubError
from hve_audit.models import PolicyDocument, RepositoryRegistration, SecurityFinding
from hve_audit.policy import PolicyEngine, load_policy
from hve_audit.storage import LocalArchive

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
        return subprocess.run(  # noqa: S603 - fixed executable and test arguments.
            [sys.executable, "-m", "hve_audit", *args],
            cwd=PROJECT_ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )

    def test_help_displays_project_name_and_description(self) -> None:
        result = self.run_cli("--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("hve-audit", result.stdout)
        self.assertIn("evidence-driven SDLC governance", result.stdout)

    def test_version_reports_package_version(self) -> None:
        result = self.run_cli("--version")

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "hve-audit 0.1.0")

    def test_policy_and_evidence_schemas_are_valid_json(self) -> None:
        for schema_name in ("policy.schema.json", "evidence.schema.json"):
            with self.subTest(schema=schema_name):
                schema_path = PROJECT_ROOT / "schemas" / schema_name
                with schema_path.open(encoding="utf-8") as schema_file:
                    json.load(schema_file)

    def test_policy_init_validate_and_profile_update(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            policy_path = Path(directory) / "policy.yaml"
            store_path = Path(directory) / "store"
            store_option = ("--store", str(store_path))

            initialized = self.run_cli(
                *store_option,
                "init",
                "--file",
                str(policy_path),
                "--profile",
                "minimal",
            )
            self.assertEqual(initialized.returncode, 0, initialized.stderr)

            validated = self.run_cli(
                *store_option, "policy", "validate", "--file", str(policy_path)
            )
            self.assertEqual(validated.returncode, 0, validated.stderr)

            updated = self.run_cli(
                *store_option,
                "policy",
                "set-profile",
                "--file",
                str(policy_path),
                "--profile",
                "critical",
            )
            self.assertEqual(updated.returncode, 0, updated.stderr)
            content = policy_path.read_text(encoding="utf-8")
            self.assertIn("profile: critical", content)
            self.assertNotIn("exception_approvers", content)
            policy = load_policy(policy_path)
            organization = PolicyDocument(allowed_repo_overrides={"profile"})
            self.assertEqual(
                PolicyEngine().resolve(organization, repository=policy).profile, "critical"
            )

    def test_report_respects_opt_ins_and_preserves_cached_findings_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store_path = root / "store"
            store = LocalArchive(store_path)
            for name, enabled in (("app", True), ("disabled", False)):
                store.register_repository(
                    RepositoryRegistration(
                        tenant="example",
                        repository=f"example/{name}",
                        enabled=enabled,
                        onboarded_at=datetime.now(UTC),
                    )
                )
            store.save_finding(
                SecurityFinding(
                    finding_id="code_scanning:1",
                    tenant="example",
                    repository="example/app",
                    source="code_scanning",
                    severity="high",
                    state="open",
                    title="Cached finding",
                )
            )
            args = [
                "--store",
                str(store_path),
                "report",
                "security",
                "--tenant",
                "example",
                "--root",
                str(root),
            ]
            with patch("hve_audit.cli.GitHubClient") as client, redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
                client.assert_not_called()
            policy_path = root / "organization.yaml"
            policy_path.write_text("hve_audit:\n  integrations:\n    code_scanning: true\n")
            output, errors = io.StringIO(), io.StringIO()
            with (
                patch("hve_audit.cli.GitHubClient") as client,
                redirect_stdout(output),
                redirect_stderr(errors),
            ):
                client.return_value.list_security_alerts.side_effect = GitHubError(
                    500, "http_error", "unavailable"
                )
                self.assertEqual(main([*args, "--organization-policy", str(policy_path)]), 0)
                client.return_value.list_security_alerts.assert_called_once_with(
                    "example/app", "code_scanning"
                )
            self.assertEqual(json.loads(output.getvalue())["data"]["open_findings"], 1)
            self.assertIn("Security refresh unavailable", errors.getvalue())

    def test_finops_fetch_requires_explicit_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = [
                "--store",
                str(root / "store"),
                "report",
                "finops",
                "--tenant",
                "example",
                "--root",
                str(root),
            ]
            with patch("hve_audit.cli.GitHubClient") as client, redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
                client.assert_not_called()
                (root / ".hve-audit.yaml").write_text(
                    "hve_audit:\n  integrations:\n    copilot_usage: true\n"
                )
                (root / "organization.yaml").write_text(
                    "allowed_repo_overrides:\n  - integrations\n"
                )
                client.return_value.get_copilot_metrics.return_value = []
                self.assertEqual(
                    main([*args, "--organization-policy", str(root / "organization.yaml")]), 0
                )
                client.return_value.get_copilot_metrics.assert_called_once_with("example")

    def test_repository_created_event_does_not_reenable_offboarded_repository(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = LocalArchive(Path(directory) / "store")
            offboarded_at = datetime.now(UTC)
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    enabled=False,
                    audit_repository="example/app-hve-audit",
                    onboarded_at=offboarded_at,
                    offboarded_at=offboarded_at,
                )
            )
            output = io.StringIO()
            with (
                patch("hve_audit.cli.GitHubClient") as client,
                redirect_stdout(output),
            ):
                client.return_value.get_repository.return_value = {
                    "archived": False,
                    "fork": False,
                }
                client.return_value.get_repository_topics.return_value = []
                result = main(
                    [
                        "--store",
                        str(Path(directory) / "store"),
                        "onboard",
                        "--repository",
                        "example/app",
                        "--organization",
                        "example",
                        "--provision",
                    ]
                )

            registration = store.list_registrations(tenant="example")[0]
            self.assertEqual(result, 0)
            self.assertFalse(registration.enabled)
            self.assertEqual(registration.offboarded_at, offboarded_at)
            client.return_value.ensure_private_repository.assert_not_called()
            self.assertEqual(json.loads(output.getvalue())["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
