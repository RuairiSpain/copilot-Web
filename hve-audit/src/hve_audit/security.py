"""Path-safe evidence collection and best-effort credential sanitization."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_FILES = 500

_REDACTIONS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED PRIVATE KEY]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "[REDACTED GITHUB TOKEN]",
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
        "[REDACTED AWS KEY]",
    ),
    (
        "bearer_token",
        re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/-]{16,}={0,2}"),
        r"\1[REDACTED]",
    ),
    (
        "credential_url",
        re.compile(r"(?i)(://[^:/@\s]+:)[^@\s]+(@)"),
        r"\1[REDACTED]\2",
    ),
    (
        "credential_assignment",
        re.compile(
            r"(?i)((?:[\"']?(?:api[_-]?key|client[_-]?secret|password|passwd|secret|access[_-]?token)[\"']?)"
            r"\s*[:=]\s*)(?P<quote>['\"])(?:\\.|(?!(?P=quote))[^\\\r\n])*(?P=quote)"
        ),
        r"\1\g<quote>[REDACTED]\g<quote>",
    ),
    (
        "credential_assignment_unquoted",
        re.compile(
            r"(?i)((?:[\"']?(?:api[_-]?key|client[_-]?secret|password|passwd|secret|access[_-]?token)[\"']?)"
            r"\s*[:=]\s*)([^'\"\s,;]{8,})"
        ),
        r"\1[REDACTED]",
    ),
)


class EvidenceSecurityError(ValueError):
    """Raised when source evidence is unsafe to collect or archive."""


@dataclass(frozen=True)
class SanitizedFile:
    path: str
    content: bytes
    sha256: str
    redactions: tuple[str, ...]


def scan_for_secrets(contents: Iterable[bytes]) -> None:
    scanner = shutil.which("gitleaks")
    if scanner is None:
        raise EvidenceSecurityError("Gitleaks is required before evidence can be archived")
    try:
        with tempfile.TemporaryDirectory(prefix="hve-audit-scan-") as directory:
            environment = {"TMPDIR": directory, "TEMP": directory, "TMP": directory}
            for name in ("SYSTEMROOT", "WINDIR"):
                if name in os.environ:
                    environment[name] = os.environ[name]
            result = subprocess.run(  # noqa: S603 - fixed flags and a trusted installed scanner.
                [
                    str(Path(scanner).resolve()),
                    "stdin",
                    "--no-banner",
                    "--redact=100",
                    "--ignore-gitleaks-allow",
                    "--exit-code=13",
                    "--config",
                    str(Path(__file__).with_name("gitleaks.toml")),
                ],
                input=b"\n".join(contents),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=directory,
                env=environment,
                timeout=60,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EvidenceSecurityError("Gitleaks could not complete the evidence scan") from exc
    if result.returncode == 13:
        raise EvidenceSecurityError("Gitleaks detected sensitive data in evidence")
    if result.returncode != 0:
        raise EvidenceSecurityError("Gitleaks failed to scan evidence")


def sanitize_text(text: str) -> tuple[str, tuple[str, ...]]:
    """Redact recognized credentials without returning their values in findings."""
    findings: list[str] = []
    sanitized = text
    for rule_id, pattern, replacement in _REDACTIONS:
        sanitized, count = pattern.subn(replacement, sanitized)
        if count:
            findings.extend([rule_id] * count)
    if _has_secret_assignment_with_high_entropy(sanitized):
        raise EvidenceSecurityError(
            "credential-like high-entropy value detected; artifact rejected"
        )
    return sanitized, tuple(findings)


def _has_secret_assignment_with_high_entropy(text: str) -> bool:
    assignment = re.compile(
        r"(?i)(?:api[_-]?key|client[_-]?secret|password|passwd|secret|access[_-]?token)"
        r"\s*[:=]\s*['\"]?([A-Za-z0-9_./+=-]{20,})"
    )
    for match in assignment.finditer(text):
        value = match.group(1)
        alphabet = set(value)
        entropy = math.log2(len(alphabet)) * len(value) if alphabet else 0
        if entropy >= 80:
            return True
    return False


def _safe_file(root: Path, candidate: Path) -> Path:
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise EvidenceSecurityError("evidence path escapes the repository root") from exc
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise EvidenceSecurityError(
                f"symbolic link is not permitted in evidence: {relative.name}"
            )
    try:
        resolved_root = root.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise EvidenceSecurityError(f"evidence path cannot be resolved: {candidate}") from exc
    if not resolved.is_relative_to(resolved_root):
        raise EvidenceSecurityError("evidence path escapes the repository root")
    if not resolved.is_file():
        raise EvidenceSecurityError("evidence entries must be regular files")
    return resolved


def _is_sensitive_filename(relative: str) -> bool:
    name = Path(relative).name.casefold()
    return (
        name == ".env"
        or name.startswith(".env.")
        or name.endswith((".pem", ".p12", ".pfx", ".key", ".kdbx"))
        or any(marker in name for marker in ("secret", "credential", "password", "private-key"))
    )


def collect_files(
    repository_root: Path,
    patterns: list[str],
    *,
    excluded_paths: set[str] | None = None,
) -> list[SanitizedFile]:
    """Collect configured text files, rejecting unsafe paths and oversized inputs."""
    try:
        root = repository_root.resolve(strict=True)
    except OSError as exc:
        raise EvidenceSecurityError(f"repository root is unavailable: {repository_root}") from exc
    if not root.is_dir():
        raise EvidenceSecurityError("repository root must be a directory")

    excluded = {path.replace("\\", "/") for path in (excluded_paths or set())}
    candidates: dict[str, Path] = {}
    for pattern in patterns:
        if pattern.startswith(("/", "\\")) or ".." in pattern.replace("\\", "/").split("/"):
            raise EvidenceSecurityError("collection patterns must remain inside the repository")
        for candidate in root.glob(pattern):
            relative = candidate.relative_to(root).as_posix()
            if relative in excluded:
                continue
            if _is_sensitive_filename(relative):
                raise EvidenceSecurityError(
                    f"sensitive filename is not eligible for evidence collection: {relative}"
                )
            candidates[relative] = candidate
    if len(candidates) > MAX_FILES:
        raise EvidenceSecurityError(f"evidence file count exceeds limit ({MAX_FILES})")

    files: list[SanitizedFile] = []
    total_bytes = 0
    for relative, candidate in sorted(candidates.items()):
        resolved = _safe_file(root, candidate)
        size = resolved.stat().st_size
        if size > MAX_FILE_BYTES:
            raise EvidenceSecurityError(f"evidence file exceeds {MAX_FILE_BYTES} bytes: {relative}")
        total_bytes += size
        if total_bytes > MAX_TOTAL_BYTES:
            raise EvidenceSecurityError(f"evidence collection exceeds {MAX_TOTAL_BYTES} bytes")
        try:
            raw = resolved.read_bytes()
        except OSError as exc:
            raise EvidenceSecurityError(f"cannot read evidence file: {relative}") from exc
        if b"\x00" in raw:
            raise EvidenceSecurityError(f"binary evidence files are not allowed: {relative}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EvidenceSecurityError(f"evidence must be valid UTF-8 text: {relative}") from exc
        sanitized, redactions = sanitize_text(text)
        content = sanitized.encode("utf-8")
        files.append(
            SanitizedFile(
                path=relative,
                content=content,
                sha256=sha256(content).hexdigest(),
                redactions=redactions,
            )
        )
    return files
