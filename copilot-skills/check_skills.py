#!/usr/bin/env python3
"""Structural and scripted-prompt checks for copilot-skills (Suite PRD section 15)."""
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
EXPECTED = {"foundry-doctor", "foundry-preview-scan", "foundry-lint", "foundry-deploy-check", "foundry-runtime-check",
            "foundry-insights", "foundry-retrieval-lab"}


def main() -> int:
    errs = []
    found = {p.parent.name for p in ROOT.glob("*/SKILL.md")}
    if found != EXPECTED:
        errs.append(f"skills {sorted(found)} != expected {sorted(EXPECTED)}")
    for skill in sorted(ROOT.glob("*/SKILL.md")):
        folder = skill.parent.name
        text = skill.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not m:
            errs.append(f"{folder}: no front matter")
            continue
        fm = yaml.safe_load(m.group(1))
        name, desc = fm.get("name", ""), fm.get("description", "")
        if name != folder or not NAME.match(name) or len(name) > 64:
            errs.append(f"{folder}: name {name!r} must equal the folder and be lowercase-hyphenated")
        if not desc or len(desc) > 1024:
            errs.append(f"{folder}: description must be 1-1024 characters")
        if "Do NOT use" not in desc or "Use when" not in desc:
            errs.append(f"{folder}: description needs 'Use when' triggers and a 'Do NOT use' line")
        for section in ("## Workflow", "## Guardrails", "## Output format"):
            if section not in text:
                errs.append(f"{folder}: missing {section}")
        meta = json.loads((skill.parent / "metadata.json").read_text())
        if meta.get("platforms") != ["github-copilot"] or meta.get("name") != folder:
            errs.append(f"{folder}: metadata.json must name the skill and list platforms [github-copilot]")
        for case in yaml.safe_load((skill.parent / "prompts.yaml").read_text()) or []:
            if case["expect"] not in text:
                errs.append(f"{folder}: prompt {case['prompt']!r} expects {case['expect']!r}, which SKILL.md does not name")
    for e in errs:
        print(e)
    print("skills ok" if not errs else f"{len(errs)} problems")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
