#!/usr/bin/env python3
"""No-install fallback for the lint-preview pack (Foundry Doctor rules FND-PRV-001..005).

Standard library only. Patterns mirror the catalogue detectors in
foundry-doctor/rules/catalog/prv/; copilot-skills/tests/test_parity.py checks both
give the same findings on the same fixtures (Suite PRD L-10).

Usage: scan_preview_usage.py [repo] [--json]
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys

CODE = {".py", ".pyi", ".cs", ".csx", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".java", ".go"}
SCRIPTS = {".sh", ".bash", ".ps1", ".psm1"}
STRUCT = {".yaml", ".yml", ".json", ".jsonc"}
EXCLUDE_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "vendor", "__pycache__", "bin", "obj"}
NOT_TESTS = ["*/test/*", "*/tests/*", "*_test.*", "*.test.*", "*.spec.*", "test_*.py", "*/fixtures/*"]
MAX_BYTES = 1 << 20

PRV001 = [re.compile(r"(?i)api[-_]?version[\"']?\s*[:=,]\s*[\"']?(\d{4}-\d{2}-\d{2}-preview)"),
          re.compile(r"(?i)api-version=(\d{4}-\d{2}-\d{2}-preview)")]
PRV001_NEAR = re.compile(r"(?i)services\.ai\.azure\.com/api/projects|/api/projects/|AIProjectClient|project_?endpoint|PROJECT_ENDPOINT")
PRV002 = re.compile(r"(?i)[\"']?foundry-features[\"']?\s*[:=,]\s*[\"']([^\"']*preview)[\"']")
PRV003 = re.compile(r"[\"'](\d{4}-\d{2}-\d{2}-preview)[\"']")
PRV003_NEG = re.compile(r"(?i)api[-_]?version|foundry-features")
PRV004 = re.compile(r"(?i)[\"']foundry-features[\"']\s*[\]]?\s*[:=,]\s*[A-Za-z_$]")
SDK = re.compile(r"(?i)^(azure-ai-(projects|agents|inference|evaluation)|@azure/ai-(projects|agents|inference)|Azure\.AI\.(Projects|Agents\.Persistent|Inference)|azure-ai-projects)$")
SDK_GO = re.compile(r"^github\.com/Azure/azure-sdk-for-go/sdk/ai/")
REQ = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)\s*(?:[=~!<>]=?|===)\s*([^\s;#,]+)")
PYPROJECT = re.compile(r"^\s*\"([A-Za-z0-9_.\-\[\]]+)\s*(?:[=~!<>]=?)\s*([^\",;\s]+)")
PKGJSON = re.compile(r"^\s*\"(@?[A-Za-z0-9_.\-/]+)\"\s*:\s*\"([^\"]+)\"")
CSPROJ = re.compile(r"(?i)<PackageReference\s+Include=\"([^\"]+)\"\s+Version=\"([^\"]+)\"")
GOMOD = re.compile(r"^\s*(?:require\s+)?([a-z0-9.\-]+\.[a-z]+/[^\s]+)\s+(v[^\s]+)")
PYPRE = re.compile(r"(?i)\d(a|b|rc|dev|alpha|beta|preview)\d*")


def is_test(rel: str) -> bool:
    p = "/" + rel
    return any(fnmatch.fnmatch(p, "*" + g if g.startswith("*/") else "*/" + g) or fnmatch.fnmatch(os.path.basename(rel), g) for g in NOT_TESTS)


def files(root: str):
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in EXCLUDE_DIRS)
        for n in sorted(names):
            p = os.path.join(d, n)
            if os.path.islink(p) or os.path.getsize(p) > MAX_BYTES:
                continue
            yield os.path.relpath(p, root).replace(os.sep, "/"), p


def scan(root: str) -> list[dict]:
    out = []
    add = lambda rule, rel, line, msg: out.append({"ruleId": rule, "file": rel, "line": line, "evidence": msg})
    for rel, p in files(root):
        ext = os.path.splitext(rel)[1].lower()
        try:
            with open(p, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if b"\0" in raw[:8192]:
            continue
        text = raw.decode("utf-8", "replace")
        lines = text.splitlines()
        base = os.path.basename(rel)
        manifest = base.endswith("requirements.txt") or base in ("pyproject.toml", "package.json", "go.mod") or base.endswith(".csproj")
        if manifest:
            for i, l in enumerate(lines, 1):
                m = None
                if base.endswith("requirements.txt"):
                    m = REQ.match(l)
                elif base == "pyproject.toml":
                    m = PYPROJECT.match(l)
                elif base == "package.json":
                    m = PKGJSON.match(l)
                elif base.endswith(".csproj"):
                    m = CSPROJ.search(l)
                elif base == "go.mod":
                    m = GOMOD.match(l)
                if not m:
                    continue
                name, ver = m.group(1), m.group(2)
                if not (SDK.search(name) or SDK_GO.search(name)):
                    continue
                v = ver.strip("\"'^~>=< ")
                pre = PYPRE.search(v) if base.endswith("requirements.txt") or base == "pyproject.toml" else "-" in v
                if pre:
                    add("FND-PRV-005", rel, i, f"pre-release Foundry SDK {name} {ver}")
        is_code, is_script, is_struct = ext in CODE, ext in SCRIPTS, ext in STRUCT
        if not (is_code or is_script or is_struct) or is_test(rel):
            continue
        for i, l in enumerate(lines, 1):
            for pat in PRV001:
                m = pat.search(l)
                if m:
                    window = "\n".join(lines[max(0, i - 16):i + 15])
                    if PRV001_NEAR.search(window):
                        add("FND-PRV-001", rel, i, f"api-version {m.group(1)} on a Foundry project endpoint call")
                    break
            m = PRV002.search(l)
            if m:
                add("FND-PRV-002", rel, i, f"Foundry-Features header value {m.group(1)}")
            if is_code or is_script:
                m = PRV003.search(l)
                if m and not PRV003_NEG.search(l):
                    add("FND-PRV-003", rel, i, f"preview API version literal {m.group(1)}")
                if PRV004.search(l):
                    add("FND-PRV-004", rel, i, "Foundry-Features header value comes from a variable")
    return out


def main(argv: list[str]) -> int:
    root = next((a for a in argv if not a.startswith("--")), ".")
    found = scan(root)
    if "--json" in argv:
        print(json.dumps({"findings": found}, indent=2))
    else:
        for f in found:
            print(f"{f['ruleId']}  {f['file']}:{f['line']}  {f['evidence']}")
        print(f"{len(found)} preview usages")
    return 1 if any(f["ruleId"] in ("FND-PRV-001", "FND-PRV-002") for f in found) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
