from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
        return subprocess.run(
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


if __name__ == "__main__":
    unittest.main()
