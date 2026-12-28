import os
from pathlib import Path
import shutil
import subprocess
import tempfile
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


class OrphanTests(unittest.TestCase):
    """Copies of deleted or renamed sources must be reported, not left active."""

    def run_in_copy(self, mode, orphan):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            for part in (".claude/agents", ".claude/skills", ".github/agents", ".github/skills", "scripts"):
                src = ROOT / part
                if src.exists():
                    shutil.copytree(src, tree / part)
            orphan_path = tree / orphan
            orphan_path.parent.mkdir(parents=True, exist_ok=True)
            orphan_path.write_text("---\nname: gone\n---\n")
            args = ["bash", SCRIPT] + ([mode] if mode else [])
            result = subprocess.run(args, cwd=tree, text=True, capture_output=True, check=False)
            return result, orphan_path.exists()

    def test_orphans_fail_and_are_not_deleted(self):
        for mode in ("--check", ""):
            for orphan in (".github/agents/egm-gone.md", ".github/skills/egm-gone/SKILL.md"):
                with self.subTest(mode=mode or "write", orphan=orphan):
                    result, still_there = self.run_in_copy(mode, orphan)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(f"orphan: {orphan}", result.stdout)
                    self.assertTrue(still_there)


if __name__ == "__main__":
    unittest.main()
