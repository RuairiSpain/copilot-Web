import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = "scripts/sync-egm-copilot.sh"


class SyncCheckTests(unittest.TestCase):
    def run_check(self, stale_path=None):
        if stale_path is None:
            command = ["bash", SCRIPT, "--check"]
        else:
            command = [
                "bash",
                "-c",
                'cmp() { if [[ "$2" == "$EGM_TEST_STALE" ]]; then return 1; '
                'fi; command cmp "$@"; }; export -f cmp; exec bash "$1" --check',
                "bash",
                SCRIPT,
            ]
        return subprocess.run(
            command,
            cwd=ROOT,
            env={**os.environ, "EGM_TEST_STALE": stale_path or ""},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_matching_copies_pass(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_stale_agent_or_skill_fails(self):
        for path in (
            ".github/agents/egm-clarity-reviewer.md",
            ".github/skills/egm-implement/SKILL.md",
        ):
            with self.subTest(path=path):
                result = self.run_check(path)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"stale: {path}", result.stdout)


if __name__ == "__main__":
    unittest.main()
