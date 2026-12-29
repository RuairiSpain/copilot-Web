"""Read-only Git metadata helpers used for evidence freshness checks."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

TRACKING_PATHS = (".copilot-tracking/", ".hve-tracking/")


class GitError(RuntimeError):
    """Raised when a read-only Git query fails."""


class GitRepository:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve(strict=True)
        if not self.path.is_dir():
            raise GitError("repository path must be a directory")

    def _run(
        self,
        *args: str,
        allowed_returncodes: tuple[int, ...] = (0,),
        input_data: bytes | None = None,
    ) -> bytes:
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            result = subprocess.run(  # noqa: S603 - fixed Git executable; arguments are validated.
                ["git", "--no-optional-locks", *args],  # noqa: S607
                cwd=self.path,
                env=env,
                input=input_data,
                check=False,
                capture_output=True,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitError(f"Git command failed: {type(exc).__name__}") from exc
        if result.returncode not in allowed_returncodes:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise GitError(f"git {' '.join(args[:2])} failed: {detail[:300]}")
        return result.stdout

    def ignored_tracking_examples(self) -> list[str]:
        root = Path(self._run("rev-parse", "--show-toplevel").decode().strip())
        examples = [
            f"{directory}/hve-audit-probe.{extension}"
            for directory in (".copilot-tracking", ".hve-tracking")
            for extension in ("md", "json")
        ]
        relative = [os.path.relpath(root / example, self.path) for example in examples]
        encoded_paths = [os.fsencode(path) for path in relative]
        ignored = self._run(
            "check-ignore",
            "--no-index",
            "-z",
            "--stdin",
            input_data=b"\0".join(encoded_paths) + b"\0",
            allowed_returncodes=(0, 1),
        )
        matched = set(ignored.split(b"\0"))
        return [
            example
            for example, path in zip(examples, encoded_paths, strict=True)
            if path in matched
        ]

    def commit_sha(self, revision: str = "HEAD") -> str:
        if revision != "HEAD" and not (
            _is_object_id(revision)
            or re.fullmatch(r"refs/remotes/hve-audit/recovery/[1-9][0-9]*", revision)
        ):
            raise GitError("revision must be HEAD, a Git object id, or an HVE recovery ref")
        sha = (
            self._run("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}")
            .decode()
            .strip()
        )
        if not _is_object_id(sha):
            raise GitError("Git returned an invalid commit id")
        return sha

    def tree_sha(self, revision: str = "HEAD") -> str:
        if revision != "HEAD" and not _is_object_id(revision):
            raise GitError("revision must be HEAD or a Git object id")
        sha = (
            self._run("rev-parse", "--verify", "--end-of-options", f"{revision}^{{tree}}")
            .decode()
            .strip()
        )
        if not _is_object_id(sha):
            raise GitError("Git returned an invalid tree id")
        return sha

    def first_parent(self, revision: str) -> str:
        if not _is_object_id(revision):
            raise GitError("revision must be a Git object id")
        parents = self._run("show", "-s", "--format=%P", revision).decode().split()
        if not parents or not _is_object_id(parents[0]):
            raise GitError("merge commit has no available first parent")
        return parents[0]

    def source_tree_hash(self, revision: str = "HEAD") -> str:
        if revision != "HEAD" and not _is_object_id(revision):
            raise GitError("revision must be HEAD or a Git object id")
        entries = self._run("ls-tree", "-r", "-z", "--full-tree", revision)
        digest = hashlib.sha256()
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            path = raw_path.decode("utf-8", errors="surrogateescape").replace("\\", "/")
            if _is_tracking_path(path):
                continue
            digest.update(metadata)
            digest.update(b"\0")
            digest.update(raw_path)
            digest.update(b"\0")
        return digest.hexdigest()

    def changed_files(
        self, base: str, head: str = "HEAD", *, include_tracking: bool = False
    ) -> list[str]:
        if not _is_object_id(base):
            raise GitError("base revision must be a Git object id")
        if head != "HEAD" and not _is_object_id(head):
            raise GitError("head revision must be HEAD or a Git object id")
        merge_base = self._run(
            "merge-base",
            "--",
            base,
            head,
        ).strip()
        if not _is_object_id(merge_base.decode()):
            raise GitError("git returned an invalid merge-base object id")
        result = self._run(
            "diff", "--name-only", "-z", "--no-renames", merge_base.decode(), head, "--"
        )
        files = []
        for raw_path in result.split(b"\0"):
            if not raw_path:
                continue
            path = raw_path.decode("utf-8", errors="surrogateescape").replace("\\", "/")
            if include_tracking or not _is_tracking_path(path):
                files.append(path)
        return sorted(set(files))

    def file_content(self, revision: str, path: str) -> bytes:
        if revision != "HEAD" and not _is_object_id(revision):
            raise GitError("revision must be HEAD or a Git object id")
        if (
            not path
            or path.startswith("/")
            or "\x00" in path
            or ".." in path.replace("\\", "/").split("/")
        ):
            raise GitError("artifact path must be relative")
        return self._run("show", f"{revision}:{path}")

    def file_exists(self, revision: str, path: str) -> bool:
        if revision != "HEAD" and not _is_object_id(revision):
            raise GitError("revision must be HEAD or a Git object id")
        if (
            not path
            or path.startswith("/")
            or "\x00" in path
            or ".." in path.replace("\\", "/").split("/")
        ):
            raise GitError("artifact path must be relative")
        entries = self._run("ls-tree", "-z", "--name-only", revision, "--", path).split(b"\0")
        return any(entry.decode("utf-8", errors="replace") == path for entry in entries)

    def fetch_pull_request_head(self, pull_request_number: int, expected_sha: str) -> str:
        if pull_request_number < 1 or not _is_object_id(expected_sha):
            raise GitError("pull-request recovery reference is invalid")
        try:
            return self.commit_sha(expected_sha)
        except GitError:
            pass
        ref = f"refs/remotes/hve-audit/recovery/{pull_request_number}"
        try:
            self._run(
                "fetch",
                "--no-tags",
                "--no-write-fetch-head",
                "origin",
                f"+refs/pull/{pull_request_number}/head:{ref}",
            )
        except GitError as exc:
            raise GitError("cannot fetch the current pull-request head for recovery") from exc
        fetched_sha = self.commit_sha(ref)
        if fetched_sha != expected_sha:
            raise GitError("pull-request head changed since the pending snapshot was captured")
        return fetched_sha

    def remote_repository(self) -> str:
        remote = self._run("remote", "get-url", "origin").decode().strip()
        if remote.startswith("git@") and ":" in remote:
            path = remote.split(":", 1)[1]
        else:
            parsed = urlsplit(remote)
            if parsed.scheme not in {"https", "ssh"} or not parsed.netloc:
                raise GitError("origin must use an HTTPS or SSH Git URL")
            path = parsed.path.lstrip("/")
        if path.endswith(".git"):
            path = path[:-4]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path):
            raise GitError("origin does not identify a GitHub owner/name repository")
        return path


def _is_tracking_path(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in TRACKING_PATHS)


def _is_object_id(value: str) -> bool:
    return len(value) in {40, 64} and all(char in "0123456789abcdefABCDEF" for char in value)
