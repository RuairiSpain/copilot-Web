"""Parity: the preview-scan fallback and `foundry-doctor lint --packs lint-preview`
report the same (rule, file, line) set on the same fixtures (Suite PRD L-10).

Set FOUNDRY_DOCTOR_BIN to a built binary; the test is skipped without one.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
SCRIPT = HERE.parent / "foundry-preview-scan" / "scripts" / "scan_preview_usage.py"
BIN = os.environ.get("FOUNDRY_DOCTOR_BIN") or shutil.which("foundry-doctor")
FIXTURES = sorted((ROOT / "foundry-doctor" / "samples" / "lint").glob("FND-PRV-00[1-5]/*"))


def script_set(d: Path) -> set:
    out = subprocess.run([sys.executable, str(SCRIPT), str(d), "--json"], capture_output=True, text=True)
    return {(f["ruleId"], f["file"], f["line"]) for f in json.loads(out.stdout)["findings"]}


def lint_set(d: Path) -> set:
    out = subprocess.run([BIN, "lint", str(d), "--packs", "lint-preview", "--profile", "prod", "--format", "json"], capture_output=True, text=True)
    rep = json.loads(out.stdout)
    return {(f["ruleId"], f["location"]["file"], f["location"]["line"]) for f in rep["findings"] if f["ruleId"] in
            {"FND-PRV-001", "FND-PRV-002", "FND-PRV-003", "FND-PRV-004", "FND-PRV-005"}}


@pytest.mark.skipif(not BIN, reason="FOUNDRY_DOCTOR_BIN not set and foundry-doctor not on PATH")
@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_parity(fixture):
    assert script_set(fixture) == lint_set(fixture)


@pytest.mark.skipif(not BIN, reason="FOUNDRY_DOCTOR_BIN not set and foundry-doctor not on PATH")
def test_parity_on_mixed_repo(tmp_path):
    for p in FIXTURES:
        for f in p.rglob("*"):
            if f.is_file():
                dest = tmp_path / p.parent.name / p.name / f.relative_to(p)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(f.read_bytes())
    assert script_set(tmp_path) == lint_set(tmp_path)


def test_script_finds_every_positive_fixture():
    assert FIXTURES, "lint fixtures not found"
    for p in FIXTURES:
        rule = p.parent.name
        got = {r for r, _, _ in script_set(p)}
        assert (rule in got) == (p.name == "positive"), (p, got)
