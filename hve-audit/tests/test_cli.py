from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from hve_audit.models import PolicyDocument
from hve_audit.policy import PolicyEngine, load_policy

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


if __name__ == "__main__":
    unittest.main()
