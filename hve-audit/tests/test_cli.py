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
from hve_audit.storage import LocalArchive, StoreError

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

    def test_ruleset_provision_is_disabled_before_github_access(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            errors = io.StringIO()
            store_path = Path(directory) / "store"
            with patch("hve_audit.cli.GitHubClient") as client, redirect_stderr(errors):
                result = main([
                    "--store",
                    str(store_path),
                    "ruleset",
                    "provision",
                    "--repository",
                    "example/app",
                    "--governance-repository",
                    "example/governance",
                    "--governance-sha",
                    "a" * 40,
                ])
            self.assertEqual(result, 2)
            self.assertIn("provisioning is disabled", errors.getvalue())
            client.assert_not_called()
            self.assertFalse(store_path.exists())

    def test_doctor_does_not_report_unready_enforcement_as_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            with (
                patch("hve_audit.cli.GitRepository") as git,
                patch("hve_audit.cli.GitHubClient"),
                patch("hve_audit.cli.verify_effective_check", return_value={"required": True}),
                redirect_stdout(output),
            ):
                git.return_value.remote_repository.return_value = "example/app"
                git.return_value.commit_sha.return_value = "a" * 40
                git.return_value.ignored_tracking_examples.return_value = []
                result = main([
                    "--store",
                    directory,
                    "doctor",
                    "--github",
                    "--root",
                    directory,
                    "--governance-repository",
                    "example/governance",
                    "--governance-sha",
                    "b" * 40,
                ])
            self.assertEqual(result, 1)
            checks = {item["name"]: item for item in json.loads(output.getvalue())["checks"]}
            self.assertEqual(checks["required_merge_check"]["status"], "ok")
            self.assertEqual(checks["enforcement_readiness"]["status"], "warning")

    def test_onboard_and_doctor_warn_when_tracking_examples_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {
                key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")
            }
            env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
            subprocess.run(  # noqa: S603 - fixed Git executable and controlled test path.
                ["git", "init", "-q", str(root)],  # noqa: S607
                check=True,
                capture_output=True,
                env=env,
            )

            def git(*args: str) -> None:
                subprocess.run(  # noqa: S603 - fixed Git executable and controlled test inputs.
                    ["git", "-C", str(root), *args],  # noqa: S607
                    check=True,
                    capture_output=True,
                    env=env,
                )

            git("remote", "add", "origin", "https://github.com/example/app.git")
            git(
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "--allow-empty",
                "-qm",
                "initial",
            )
            (root / ".gitignore").write_text(".copilot-tracking/\n")
            (root / ".copilot-tracking").mkdir()
            (root / ".copilot-tracking" / "hve-audit-probe.md").write_text("existing evidence")
            git("add", "-f", ".copilot-tracking/hve-audit-probe.md")
            nested = root / "nested"
            nested.mkdir()
            store = root / "store"
            with patch.dict(os.environ, env, clear=True):
                doctor = self.run_cli("--store", str(store), "doctor", "--root", str(nested))
                self.assertEqual(doctor.returncode, 1, doctor.stderr)
                checks = json.loads(doctor.stdout)["checks"]
                tracking = next(item for item in checks if item["name"] == "tracking_gitignore")
                self.assertEqual(tracking["status"], "warning")
                self.assertEqual(
                    tracking["ignored_examples"],
                    [
                        ".copilot-tracking/hve-audit-probe.md",
                        ".copilot-tracking/hve-audit-probe.json",
                    ],
                )
                output, errors = io.StringIO(), io.StringIO()
                with (
                    patch("hve_audit.cli.GitHubClient") as client,
                    redirect_stdout(output),
                    redirect_stderr(errors),
                ):
                    client.return_value.get_repository_topics.return_value = []
                    self.assertEqual(
                        main(["--store", str(store), "onboard", "--root", str(nested)]), 0
                    )
                self.assertIn("Git ignores example evidence paths", errors.getvalue())
                (root / ".gitignore").write_text("")
                doctor = self.run_cli("--store", str(store), "doctor", "--root", str(nested))
                self.assertEqual(doctor.returncode, 0, doctor.stderr)
                checks = json.loads(doctor.stdout)["checks"]
                tracking = next(item for item in checks if item["name"] == "tracking_gitignore")
                self.assertEqual(tracking["status"], "ok")
                self.assertEqual(tracking["ignored_examples"], [])

    def test_index_rebuild_reports_partial_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            with (
                patch("hve_audit.cli.GitHubClient"),
                patch(
                    "hve_audit.cli.import_audit_repository",
                    side_effect=[
                        {"audit_repository": "example/a", "imported": 1},
                        StoreError("archive object failed integrity verification"),
                    ],
                ),
                redirect_stdout(output),
            ):
                result = main(
                    [
                        "--store",
                        str(Path(directory) / "store"),
                        "index",
                        "rebuild",
                        "--audit-repository",
                        "example/a",
                        "--audit-repository",
                        "example/b",
                    ]
                )
            self.assertEqual(result, 1)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["results"][0]["imported"], 1)
            self.assertEqual(payload["failures"][0]["audit_repository"], "example/b")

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

    def test_retired_finops_api_is_unavailable_even_with_opt_in(self) -> None:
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
            output = io.StringIO()
            with patch("hve_audit.cli.GitHubClient") as client, redirect_stdout(output):
                self.assertEqual(main(args), 0)
                client.assert_not_called()
                self.assertEqual(json.loads(output.getvalue())["data"]["status"], "unavailable")
                (root / ".hve-audit.yaml").write_text(
                    "hve_audit:\n  integrations:\n    copilot_usage: true\n"
                )
                (root / "organization.yaml").write_text(
                    "allowed_repo_overrides:\n  - integrations\n"
                )
                output.seek(0)
                output.truncate()
                self.assertEqual(
                    main([*args, "--organization-policy", str(root / "organization.yaml")]), 0
                )
                client.assert_not_called()
                self.assertEqual(json.loads(output.getvalue())["data"]["status"], "unavailable")

    def test_finops_fetches_only_when_policy_and_download_host_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = root / "organization.yaml"
            policy_path.write_text("hve_audit:\n  integrations:\n    copilot_usage: true\n")
            args = [
                "--store",
                str(root / "store"),
                "report",
                "finops",
                "--tenant",
                "example",
                "--root",
                str(root),
                "--organization-policy",
                str(policy_path),
                "--metrics-download-host",
                "reports.example.invalid",
            ]
            output = io.StringIO()
            with (
                patch("hve_audit.cli.GitHubClient"),
                patch(
                    "hve_audit.cli.fetch_organization_metrics",
                    return_value={"status": "available", "distinct_active_users_28d": 3},
                ) as fetch,
                redirect_stdout(output),
            ):
                self.assertEqual(main(args), 0)
                self.assertEqual(
                    json.loads(output.getvalue())["data"]["distinct_active_users_28d"], 3
                )
                self.assertEqual(fetch.call_args.kwargs["download_host"], "reports.example.invalid")
            policy_path.write_text("hve_audit: {}\n")
            with (
                patch("hve_audit.cli.GitHubClient") as client,
                patch("hve_audit.cli.fetch_organization_metrics") as fetch,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(args), 0)
                client.assert_not_called()
                fetch.assert_not_called()
            policy_path.write_text("hve_audit:\n  integrations:\n    copilot_usage: true\n")
            output = io.StringIO()
            with (
                patch("hve_audit.cli.GitHubClient"),
                patch(
                    "hve_audit.cli.fetch_organization_metrics",
                    side_effect=GitHubError(403, "denied", "unavailable"),
                ),
                redirect_stdout(output),
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main(args), 1)
                self.assertEqual(json.loads(output.getvalue())["data"]["status"], "unavailable")

    def test_reonboarding_provisions_current_partition_without_changing_registration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store_path = Path(directory) / "store"
            store = LocalArchive(store_path)
            store.register_repository(
                RepositoryRegistration(
                    tenant="example",
                    repository="example/app",
                    audit_repository="example/app-hve-audit-2000-01",
                    onboarded_at=datetime(2000, 1, 1, tzinfo=UTC),
                )
            )
            with patch("hve_audit.cli.GitHubClient") as client, redirect_stdout(io.StringIO()):
                client.return_value.get_repository.return_value = {"fork": False, "archived": False}
                client.return_value.get_repository_topics.return_value = []
                result = main(
                    [
                        "--store",
                        str(store_path),
                        "onboard",
                        "--repository",
                        "example/app",
                        "--organization",
                        "example",
                        "--provision",
                    ]
                )
                self.assertEqual(result, 0)
                provisioned = client.return_value.ensure_private_repository.call_args.args[0]
                self.assertRegex(provisioned, r"^example/app-hve-audit-\d{4}-\d{2}$")
                self.assertNotEqual(provisioned, "example/app-hve-audit-2000-01")
            registration = store.get_registration(tenant="example", repository="example/app")
            self.assertEqual(registration.audit_repository, "example/app-hve-audit-2000-01")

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
