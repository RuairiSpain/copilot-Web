"""Extract limited, self-declared HVE execution metadata from committed evidence."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath

from hve_audit.git import GitError, GitRepository
from hve_audit.security import SanitizedFile, sanitize_text

_STATE = re.compile(r"^\.copilot-tracking/rpi-sessions/\d{4}-\d{2}-\d{2}/[^/]+/[^/]+-state\.json$")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:+/-]{0,79}$")
_ISOLATION = {"fresh-subagent", "fresh-session", "inline"}
_CAMEL = {
    "critique_isolation": "critiqueIsolation",
    "review_isolation": "reviewIsolation",
    "refine_isolation": "refineIsolation",
    "reasoning_effort": "reasoningEffort",
    "context_tier": "contextTier",
}
_COPILOT_TRAILER = re.compile(
    r"^copilot-swe-agent\[bot\]\s*<198982749\+copilot@users\.noreply\.github\.com>$",
    re.IGNORECASE,
)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and _SAFE_VALUE.fullmatch(value) else None


def collect_declared_github_provenance(
    commits: list[dict[str, object]], *, final_head_sha: str, pull_request_author: object
) -> str | None:
    observations: list[dict[str, str]] = []
    incomplete = False
    if (
        isinstance(pull_request_author, dict)
        and pull_request_author.get("id") == 198982749
        and pull_request_author.get("type") == "Bot"
    ):
        observations.append({"source": "github_pr_author", "agent": "github-copilot"})
    if commits:
        if str(commits[-1].get("sha", "")).casefold() != final_head_sha.casefold():
            incomplete = True
        else:
            for commit in commits:
                sha = commit.get("sha")
                details = commit.get("commit")
                message = details.get("message") if isinstance(details, dict) else None
                if (
                    not isinstance(sha, str)
                    or not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", sha)
                    or not isinstance(message, str)
                    or len(message) > 250_000
                ):
                    incomplete = True
                    continue
                footer = message.replace("\r\n", "\n").rstrip().rsplit("\n\n", 1)[-1]
                lines = footer.splitlines()
                if not lines or not all(re.match(r"^[A-Za-z0-9-]+:\s*.+$", line) for line in lines):
                    continue
                for line in lines:
                    name, value = line.split(":", 1)
                    if name.casefold() == "co-authored-by" and _COPILOT_TRAILER.fullmatch(
                        value.strip()
                    ):
                        observations.append(
                            {
                                "source": "commit_trailer",
                                "agent": "github-copilot",
                                "commit_sha": sha,
                            }
                        )
    if not observations and not incomplete:
        return None
    document = {
        "status": "declared" if observations else "unavailable",
        "incomplete": incomplete,
        "observations": observations,
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"))
    if len(encoded) > 2000:
        return json.dumps({"status": "unavailable", "incomplete": True, "observations": []})
    return encoded


def collect_declared_hve_provenance(
    repository: GitRepository,
    files: list[SanitizedFile],
    *,
    commit_sha: str,
    base_sha: str | None,
) -> str | None:
    candidates = [item for item in files if _STATE.fullmatch(item.path)]
    if not candidates:
        return None
    changed = (
        set(repository.changed_files(base_sha, commit_sha, include_tracking=True))
        if base_sha
        else None
    )
    observations: list[dict[str, object]] = []
    incomplete = False
    for item in candidates:
        if changed is not None and item.path not in changed:
            continue
        try:
            committed = repository.file_content(commit_sha, item.path).decode("utf-8")
        except (GitError, UnicodeDecodeError):
            continue
        sanitized, _ = sanitize_text(committed)
        if sanitized.encode() != item.content:
            continue
        try:
            state = json.loads(item.content)
        except (ValueError, UnicodeDecodeError):
            incomplete = True
            continue
        if not isinstance(state, dict):
            incomplete = True
            continue
        metadata = state.get("execution_metadata")
        if not isinstance(metadata, dict):
            continue
        entry: dict[str, object] = {
            "session_ref_sha256": hashlib.sha256(
                str(PurePosixPath(item.path).parent).encode()
            ).hexdigest(),
        }
        for field in ("critique_isolation", "review_isolation", "refine_isolation"):
            value = metadata.get(field, metadata.get(_CAMEL[field]))
            if isinstance(value, str) and value in _ISOLATION:
                entry[field] = value
            elif value is not None:
                incomplete = True
        raw_runs = metadata.get("subagent_runs", metadata.get("subagentRuns"))
        if raw_runs is not None and not isinstance(raw_runs, list):
            incomplete = True
            raw_runs = []
        runs: list[dict[str, object]] = []
        for raw in raw_runs or []:
            if not isinstance(raw, dict):
                incomplete = True
                continue
            run: dict[str, object] = {}
            for field in ("phase", "skill", "agent", "model", "reasoning_effort", "context_tier"):
                value = raw.get(field, raw.get(_CAMEL.get(field, "")))
                if value is not None:
                    safe = _text(value)
                    if safe is None:
                        incomplete = True
                    else:
                        run[field] = safe
            isolated = raw.get("isolated")
            if isinstance(isolated, bool):
                run["isolated"] = isolated
            elif isolated is not None:
                incomplete = True
            if run:
                runs.append(run)
        if runs:
            entry["subagent_runs"] = runs
        if len(entry) > 1:
            observations.append(entry)
    if not observations and not incomplete:
        return None
    document = {
        "status": "declared" if observations else "unavailable",
        "incomplete": incomplete,
        "sessions": observations,
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"))
    if len(encoded) > 2000:
        # Never silently present a truncated declaration as complete.
        return json.dumps({"status": "unavailable", "incomplete": True, "sessions": []})
    return encoded
