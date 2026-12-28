"""Content-addressed local evidence store with transactional metadata."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from hve_audit.models import (
    ApprovalRecord,
    ArtifactKind,
    EffectivePolicy,
    EvidenceArtifact,
    EvidenceChange,
    EvidenceSnapshot,
    EvidenceSource,
    ExceptionRecord,
    OperationRecord,
    RepositoryRegistration,
    SecurityFinding,
    TraceLink,
    ValidationReport,
)
from hve_audit.security import SanitizedFile, sanitize_text, scan_for_secrets


class StoreError(RuntimeError):
    """Raised when an archive operation cannot preserve evidence integrity."""


def default_store_path() -> Path:
    return Path(os.environ.get("HVE_AUDIT_HOME", Path.home() / ".local/share/hve-audit"))


def _tenant_slug(value: str) -> str:
    if not value or value in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        raise StoreError("tenant must be a safe repository-owner slug")
    return value.casefold()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _json_text(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _snapshot_id(
    *,
    tenant: str,
    source: EvidenceSource,
    change: EvidenceChange,
    category: str,
    hve_version: str | None,
    metadata: dict[str, str],
    approvals: list[ApprovalRecord],
    exception: ExceptionRecord | None,
    artifacts: list[tuple[str, str]],
) -> str:
    inputs = {
        "tenant": tenant,
        "repository": source.repository.casefold(),
        "commit": source.commit_sha,
        "tree": source.tree_sha,
        "change": change.model_dump(mode="json"),
        "category": category,
        "hve_version": hve_version,
        "metadata": metadata,
        "approvals": [item.model_dump(mode="json") for item in approvals],
        "exception": exception.model_dump(mode="json") if exception else None,
        "artifacts": sorted(artifacts),
    }
    return hashlib.sha256(_json_text(inputs).encode()).hexdigest()[:24]


def immutable_snapshot_data(snapshot: EvidenceSnapshot) -> dict[str, object]:
    data = snapshot.model_dump(mode="json", exclude={"generated_at", "active", "protected"})
    for artifact in data["artifacts"]:
        artifact.pop("generated_at", None)
    return data


def verify_snapshot_integrity(snapshot: EvidenceSnapshot, objects: dict[str, bytes]) -> None:
    tenant = _tenant_slug(snapshot.source.repository.split("/", 1)[0])
    artifact_paths = [artifact.path for artifact in snapshot.artifacts]
    if len(set(artifact_paths)) != len(artifact_paths):
        raise StoreError("remote snapshot contains duplicate artifact paths")
    expected = _snapshot_id(
        tenant=tenant,
        source=snapshot.source,
        change=snapshot.change,
        category=snapshot.category,
        hve_version=snapshot.hve_version,
        metadata=snapshot.metadata,
        approvals=snapshot.approvals,
        exception=snapshot.exception,
        artifacts=[(item.path, item.sha256) for item in snapshot.artifacts],
    )
    if expected != snapshot.snapshot_id:
        raise StoreError("remote snapshot identifier does not match its content")
    digests = {item.sha256 for item in snapshot.artifacts}
    if set(objects) != digests or any(
        hashlib.sha256(content).hexdigest() != digest for digest, content in objects.items()
    ):
        raise StoreError("remote snapshot objects failed integrity verification")
    exception = snapshot.exception
    if exception is not None and (
        exception.repository.casefold() != snapshot.source.repository.casefold()
        or exception.pull_request_number != snapshot.change.pull_request_number
        or sanitize_text(exception.reason)[1]
    ):
        raise StoreError("remote snapshot exception is inconsistent or unsanitized")


class LocalArchive:
    """Store evidence outside the application repository by default."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or default_store_path()).expanduser()
        try:
            if self.root.is_symlink():
                raise StoreError("archive root may not be a symbolic link")
            existed = self.root.exists()
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root = self.root.resolve(strict=True)
            if not self.root.is_dir():
                raise StoreError("archive root must be a directory")
            if existed and os.name != "nt" and self.root.stat().st_mode & 0o077:
                raise StoreError("archive root permissions must not allow group or other access")
            if not existed:
                os.chmod(self.root, 0o700)
        except OSError as exc:
            raise StoreError(f"cannot initialize archive root: {exc.strerror}") from exc
        self.objects = self.root / "objects" / "sha256"
        self.objects.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.objects.is_symlink():
            raise StoreError("object store may not be a symbolic link")
        if os.name != "nt":
            os.chmod(self.objects, 0o700)
        self.database = self.root / "index.sqlite3"
        if self.database.is_symlink():
            raise StoreError("archive index may not be a symbolic link")
        self._initialize()

    def _connect(self) -> closing[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=20, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        return closing(connection)

    def _initialize(self) -> None:
        try:
            with self._connect() as connection:
                connection.executescript(
                    """
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS snapshots (
                        snapshot_id TEXT PRIMARY KEY,
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        category TEXT NOT NULL,
                        active INTEGER NOT NULL,
                        protected INTEGER NOT NULL,
                        manifest_json TEXT NOT NULL,
                        UNIQUE(tenant, repository, snapshot_id)
                    );
                    CREATE INDEX IF NOT EXISTS snapshots_scope
                        ON snapshots(tenant, repository, created_at);
                    CREATE TABLE IF NOT EXISTS snapshot_objects (
                        snapshot_id TEXT NOT NULL
                            REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
                        sha256 TEXT NOT NULL,
                        PRIMARY KEY(snapshot_id, sha256)
                    );
                    CREATE INDEX IF NOT EXISTS snapshot_objects_hash ON snapshot_objects(sha256);
                    CREATE TABLE IF NOT EXISTS operations (
                        operation_id TEXT PRIMARY KEY,
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        record_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS exceptions (
                        exception_id TEXT PRIMARY KEY,
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        record_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS trace_links (
                        link_id TEXT PRIMARY KEY,
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        source_id TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        record_json TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS approvals (
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        pull_request_number INTEGER NOT NULL,
                        source_commit_sha TEXT NOT NULL,
                        approver TEXT NOT NULL,
                        role TEXT NOT NULL,
                        approved_at TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        PRIMARY KEY(
                            tenant, repository, pull_request_number, source_commit_sha,
                            approver, role, approved_at
                        )
                    );
                    CREATE TABLE IF NOT EXISTS findings (
                        finding_id TEXT NOT NULL,
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        PRIMARY KEY(tenant, repository, finding_id)
                    );
                    CREATE TABLE IF NOT EXISTS repositories (
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        PRIMARY KEY(tenant, repository)
                    );
                    CREATE TABLE IF NOT EXISTS validation_reports (
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        checked_at TEXT NOT NULL,
                        snapshot_id TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        PRIMARY KEY(tenant, repository, snapshot_id)
                    );
                    CREATE TABLE IF NOT EXISTS historical_validation_claims (
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        snapshot_id TEXT NOT NULL
                            REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
                        digest TEXT NOT NULL,
                        audit_repository TEXT NOT NULL,
                        archive_commit TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        PRIMARY KEY(snapshot_id, digest, audit_repository)
                    );
                    CREATE TABLE IF NOT EXISTS remote_index_imports (
                        tenant TEXT NOT NULL,
                        repository TEXT NOT NULL,
                        PRIMARY KEY(tenant, repository)
                    );
                    CREATE TABLE IF NOT EXISTS remote_imported_snapshots (
                        snapshot_id TEXT PRIMARY KEY
                            REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
                    );
                    """
                )
            os.chmod(self.database, 0o600)
        except (OSError, sqlite3.Error) as exc:
            raise StoreError(f"cannot initialize archive index: {type(exc).__name__}") from exc

    def archive(
        self,
        *,
        tenant: str,
        source: EvidenceSource,
        change: EvidenceChange,
        files: list[SanitizedFile],
        hve_version: str | None = None,
        approvals: list[ApprovalRecord] | None = None,
        exception: ExceptionRecord | None = None,
        category: str = "unmerged",
        active: bool = False,
        protected: bool = False,
        metadata: dict[str, str] | None = None,
    ) -> EvidenceSnapshot:
        tenant = _tenant_slug(tenant)
        now = _utcnow()
        if category not in {"merged", "unmerged", "abandoned", "failed", "operational"}:
            raise StoreError("unsupported snapshot retention category")
        safe_metadata: dict[str, str] = {}
        for key, value in (metadata or {}).items():
            if len(key) > 100 or len(value) > 2000:
                raise StoreError("snapshot metadata exceeds field limits")
            safe_value, redactions = sanitize_text(value)
            if redactions:
                safe_metadata[key] = safe_value
            else:
                safe_metadata[key] = value
        snapshot_id = _snapshot_id(
            tenant=tenant,
            source=source,
            change=change,
            category=category,
            hve_version=hve_version,
            metadata=safe_metadata,
            approvals=approvals or [],
            exception=exception,
            artifacts=[(item.path, item.sha256) for item in files],
        )
        artifacts: list[EvidenceArtifact] = []
        for item in files:
            artifacts.append(
                EvidenceArtifact(
                    kind=artifact_kind_for_path(item.path),
                    path=item.path,
                    sha256=item.sha256,
                    generated_at=now,
                )
            )
        snapshot = EvidenceSnapshot(
            snapshot_id=snapshot_id,
            source=source,
            change=change,
            generated_at=now,
            hve_version=hve_version,
            artifacts=artifacts,
            approvals=approvals or [],
            active=active,
            protected=protected,
            category=category,  # type: ignore[arg-type]
            metadata=safe_metadata,
            exception=exception,
        )
        manifest = _json_text(snapshot.model_dump(mode="json"))
        scan_for_secrets([manifest.encode("utf-8"), *(item.content for item in files)])
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                for item in files:
                    self._write_object(item.sha256, item.content)
                connection.execute(
                    """INSERT OR IGNORE INTO snapshots
                       (snapshot_id, tenant, repository, created_at, category, active,
                        protected, manifest_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        snapshot_id,
                        tenant,
                        source.repository.casefold(),
                        now.isoformat(),
                        category,
                        int(active),
                        int(protected),
                        manifest,
                    ),
                )
                stored = connection.execute(
                    "SELECT manifest_json FROM snapshots WHERE snapshot_id=?", (snapshot_id,)
                ).fetchone()
                if stored is None:
                    raise StoreError("snapshot index write was not visible")
                stored_snapshot = EvidenceSnapshot.model_validate_json(stored["manifest_json"])
                stored_artifacts = {
                    (item.path, item.sha256, item.kind) for item in stored_snapshot.artifacts
                }
                current_artifacts = {(item.path, item.sha256, item.kind) for item in artifacts}
                if (
                    stored_snapshot.source != source
                    or stored_snapshot.change != change
                    or stored_snapshot.approvals != (approvals or [])
                    or stored_snapshot.exception != exception
                    or stored_artifacts != current_artifacts
                    or stored_snapshot.metadata != safe_metadata
                ):
                    raise StoreError("snapshot id collision or conflicting archive metadata")
                stored_snapshot = EvidenceSnapshot.model_validate(
                    {
                        **stored_snapshot.model_dump(mode="python"),
                        "active": active,
                        "protected": stored_snapshot.protected or protected,
                    }
                )
                connection.execute(
                    """UPDATE snapshots
                       SET active=?, protected=?, manifest_json=?
                       WHERE snapshot_id=? AND tenant=? AND repository=?""",
                    (
                        int(stored_snapshot.active),
                        int(stored_snapshot.protected),
                        _json_text(stored_snapshot.model_dump(mode="json")),
                        snapshot_id,
                        tenant,
                        source.repository.casefold(),
                    ),
                )
                connection.executemany(
                    "INSERT OR IGNORE INTO snapshot_objects (snapshot_id, sha256) VALUES (?, ?)",
                    [(snapshot_id, item.sha256) for item in files],
                )
                connection.commit()
        except sqlite3.Error as exc:
            raise StoreError(f"cannot index evidence snapshot: {type(exc).__name__}") from exc
        return stored_snapshot

    def import_snapshot(self, snapshot: EvidenceSnapshot, objects: dict[str, bytes]) -> bool:
        tenant = _tenant_slug(snapshot.source.repository.split("/", 1)[0])
        verify_snapshot_integrity(snapshot, objects)
        digests = {item.sha256 for item in snapshot.artifacts}
        exception = snapshot.exception
        manifest = _json_text(snapshot.model_dump(mode="json"))
        scan_for_secrets([manifest.encode("utf-8"), *objects.values()])
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT tenant, repository, manifest_json FROM snapshots WHERE snapshot_id=?",
                    (snapshot.snapshot_id,),
                ).fetchone()
                if row is not None:
                    existing = EvidenceSnapshot.model_validate_json(row["manifest_json"])
                    if (
                        row["tenant"] != tenant
                        or row["repository"] != snapshot.source.repository.casefold()
                        or immutable_snapshot_data(existing) != immutable_snapshot_data(snapshot)
                    ):
                        raise StoreError("remote snapshot conflicts with existing local evidence")
                for digest, content in objects.items():
                    self._write_object(digest, content)
                if row is None:
                    connection.execute(
                        """INSERT INTO snapshots
                           (snapshot_id, tenant, repository, created_at, category, active,
                            protected, manifest_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            snapshot.snapshot_id,
                            tenant,
                            snapshot.source.repository.casefold(),
                            snapshot.generated_at.isoformat(),
                            snapshot.category,
                            int(snapshot.active),
                            int(snapshot.protected),
                            manifest,
                        ),
                    )
                    connection.execute(
                        "INSERT INTO remote_imported_snapshots (snapshot_id) VALUES (?)",
                        (snapshot.snapshot_id,),
                    )
                else:
                    protected = existing.protected or snapshot.protected
                    active = existing.active or snapshot.active
                    if protected != existing.protected or active != existing.active:
                        updated = existing.model_copy(
                            update={"protected": protected, "active": active}
                        )
                        connection.execute(
                            """UPDATE snapshots SET active=?, protected=?, manifest_json=?
                               WHERE snapshot_id=?""",
                            (
                                int(active),
                                int(protected),
                                _json_text(updated.model_dump(mode="json")),
                                snapshot.snapshot_id,
                            ),
                        )
                connection.executemany(
                    "INSERT OR IGNORE INTO snapshot_objects (snapshot_id, sha256) VALUES (?, ?)",
                    [(snapshot.snapshot_id, digest) for digest in digests],
                )
                if exception is not None:
                    prior_exception = connection.execute(
                        """SELECT tenant, repository, record_json FROM exceptions
                           WHERE exception_id=?""",
                        (exception.exception_id,),
                    ).fetchone()
                    if prior_exception is not None and (
                        prior_exception["tenant"] != tenant
                        or prior_exception["repository"] != snapshot.source.repository.casefold()
                        or prior_exception["record_json"] != exception.model_dump_json()
                    ):
                        raise StoreError("remote snapshot exception conflicts with local evidence")
                    connection.execute(
                        """INSERT OR IGNORE INTO exceptions
                           (exception_id, tenant, repository, expires_at, record_json)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            exception.exception_id,
                            tenant,
                            snapshot.source.repository.casefold(),
                            exception.expires_at.isoformat(),
                            exception.model_dump_json(),
                        ),
                    )
                connection.execute(
                    "INSERT OR IGNORE INTO remote_index_imports (tenant, repository) VALUES (?, ?)",
                    (tenant, snapshot.source.repository.casefold()),
                )
                connection.commit()
        except sqlite3.Error as exc:
            raise StoreError(f"cannot import evidence snapshot: {type(exc).__name__}") from exc
        return row is None

    def imported_repositories(self, *, tenant: str) -> set[str]:
        rows = self._query_all(
            "SELECT repository FROM remote_index_imports WHERE tenant=?", (_tenant_slug(tenant),)
        )
        return {row["repository"] for row in rows}

    def is_remote_imported_snapshot(self, snapshot_id: str) -> bool:
        return (
            self._query_one(
                "SELECT snapshot_id FROM remote_imported_snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            )
            is not None
        )

    def mark_remote_index_import(self, *, repository: str) -> None:
        tenant = _tenant_slug(repository.split("/", 1)[0])
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO remote_index_imports (tenant, repository) VALUES (?, ?)",
                    (tenant, repository.casefold()),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot record remote index import: {type(exc).__name__}") from exc

    def _write_object(self, digest: str, content: bytes) -> Path:
        if hashlib.sha256(content).hexdigest() != digest:
            raise StoreError("object digest does not match content")
        target = self.objects / digest[:2] / digest
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.is_symlink():
            raise StoreError("stored objects may not be symbolic links")
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise StoreError("stored object failed integrity verification")
            return target
        _atomic_write(target, content, mode=0o600)
        return target

    def get_snapshot(self, snapshot_id: str, *, tenant: str, repository: str) -> EvidenceSnapshot:
        row = self._query_one(
            "SELECT manifest_json FROM snapshots WHERE snapshot_id=? AND tenant=? AND repository=?",
            (snapshot_id, _tenant_slug(tenant), repository.casefold()),
        )
        if row is None:
            raise StoreError("snapshot not found in the requested tenant/repository")
        try:
            return EvidenceSnapshot.model_validate_json(row["manifest_json"])
        except ValueError as exc:
            raise StoreError("stored snapshot manifest failed validation") from exc

    def list_snapshots(
        self, *, tenant: str | None = None, repository: str | None = None
    ) -> list[EvidenceSnapshot]:
        clauses: list[str] = []
        values: list[str] = []
        if tenant is not None:
            clauses.append("tenant=?")
            values.append(_tenant_slug(tenant))
        if repository is not None:
            clauses.append("repository=?")
            values.append(repository.casefold())
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    f"SELECT manifest_json FROM snapshots{where} ORDER BY created_at",  # noqa: S608 - clauses are fixed SQL fragments; values are bound.
                    values,
                ).fetchall()
            return [EvidenceSnapshot.model_validate_json(row["manifest_json"]) for row in rows]
        except (sqlite3.Error, ValueError) as exc:
            raise StoreError(f"cannot list evidence snapshots: {type(exc).__name__}") from exc

    def get_object(self, digest: str) -> bytes:
        if not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise StoreError("object hash must be a SHA-256 digest")
        path = self.objects / digest[:2] / digest
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise StoreError("evidence object is unavailable") from exc
        if hashlib.sha256(content).hexdigest() != digest.casefold():
            raise StoreError("evidence object failed integrity verification")
        return content

    def restore(
        self,
        snapshot: EvidenceSnapshot,
        destination: Path,
        *,
        selected_paths: set[str] | None = None,
        force: bool = False,
    ) -> list[Path]:
        root = destination.expanduser().resolve()
        restored: list[Path] = []
        prefix = root / "historical-context" / snapshot.snapshot_id
        prefix.mkdir(parents=True, exist_ok=True)
        if not prefix.resolve().is_relative_to(root):
            raise StoreError("historical context directory escapes the destination")
        for artifact in snapshot.artifacts:
            if selected_paths is not None and artifact.path not in selected_paths:
                continue
            relative = PurePosixPath(artifact.path)
            if relative.is_absolute() or ".." in relative.parts:
                raise StoreError("stored artifact path failed restoration safety check")
            target = prefix.joinpath(*relative.parts)
            if target.exists() and not force:
                raise StoreError(f"refusing to overwrite restored artifact: {artifact.path}")
            content = self.get_object(artifact.sha256)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.resolve().is_relative_to(prefix.resolve()) or target.is_symlink():
                raise StoreError("restored artifact path escapes the destination")
            _atomic_write(target, content, mode=0o600)
            restored.append(target)
        notice = {
            "classification": "historical_context",
            "snapshot_id": snapshot.snapshot_id,
            "source_repository": snapshot.source.repository,
            "source_commit_sha": snapshot.source.commit_sha,
            "generated_at": snapshot.generated_at.isoformat(),
            "warning": "Historical evidence is context and may not describe current code.",
        }
        _atomic_write(
            prefix / "HISTORICAL_CONTEXT.json",
            (_json_text(notice) + "\n").encode(),
            mode=0o600,
        )
        return restored

    def save_exception(self, record: ExceptionRecord, *, tenant: str) -> None:
        tenant = _tenant_slug(tenant)
        safe_reason, reason_findings = sanitize_text(record.reason)
        if reason_findings:
            record = ExceptionRecord.model_validate(
                {**record.model_dump(mode="python"), "reason": safe_reason}
            )
        existing = self._query_one(
            "SELECT tenant, repository, record_json FROM exceptions WHERE exception_id=?",
            (record.exception_id,),
        )
        if existing is not None:
            if (
                existing["tenant"] != tenant
                or existing["repository"] != record.repository.casefold()
            ):
                raise StoreError("exception identifier already belongs to another tenant")
            if existing["record_json"] != record.model_dump_json():
                raise StoreError("exception records are immutable once recorded")
            return
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO exceptions
                       (exception_id, tenant, repository, expires_at, record_json)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(exception_id) DO NOTHING""",
                    (
                        record.exception_id,
                        tenant,
                        record.repository.casefold(),
                        record.expires_at.isoformat(),
                        record.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot save exception record: {type(exc).__name__}") from exc

    def list_exceptions(self, *, tenant: str, repository: str) -> list[ExceptionRecord]:
        rows = self._query_all(
            (
                "SELECT record_json FROM exceptions WHERE tenant=? AND repository=? "
                "ORDER BY expires_at"
            ),
            (_tenant_slug(tenant), repository.casefold()),
        )
        return [ExceptionRecord.model_validate_json(row["record_json"]) for row in rows]

    def save_trace_link(self, link: TraceLink) -> None:
        for value in (link.source_id, link.target_id, link.recorded_by):
            sanitized, findings = sanitize_text(value)
            if findings or sanitized != value:
                raise StoreError("trace-link metadata contains sensitive values")
        existing = self._query_one(
            "SELECT tenant, repository, record_json FROM trace_links WHERE link_id=?",
            (link.link_id,),
        )
        if existing is not None:
            if (
                existing["tenant"] != _tenant_slug(link.tenant)
                or existing["repository"] != link.repository.casefold()
            ):
                raise StoreError("trace-link identifier already belongs to another tenant")
            existing_link = TraceLink.model_validate_json(existing["record_json"])
            unchanged_identity = (
                existing_link.tenant == link.tenant
                and existing_link.repository == link.repository
                and existing_link.relation == link.relation
                and existing_link.source_id == link.source_id
                and existing_link.target_id == link.target_id
                and existing_link.source_sha256 == link.source_sha256
            )
            if not unchanged_identity:
                raise StoreError("trace-link identity fields are immutable once recorded")
            if existing_link.verified != link.verified:
                updated = TraceLink.model_validate(
                    {
                        **link.model_dump(mode="python"),
                        "recorded_at": existing_link.recorded_at,
                    }
                )
                try:
                    with self._connect() as connection:
                        connection.execute(
                            "UPDATE trace_links SET record_json=? WHERE link_id=?",
                            (updated.model_dump_json(), link.link_id),
                        )
                except sqlite3.Error as exc:
                    raise StoreError(
                        f"cannot update trace-link state: {type(exc).__name__}"
                    ) from exc
            return
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT OR IGNORE INTO trace_links
                       (link_id, tenant, repository, relation, source_id, target_id, record_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        link.link_id,
                        _tenant_slug(link.tenant),
                        link.repository.casefold(),
                        link.relation,
                        link.source_id,
                        link.target_id,
                        link.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot save trace link: {type(exc).__name__}") from exc

    def save_approval(
        self, approval: ApprovalRecord, *, tenant: str, repository: str, authoritative: bool = False
    ) -> None:
        try:
            with self._connect() as connection:
                if approval.github_review_id is not None:
                    identity = (
                        _tenant_slug(tenant),
                        repository.casefold(),
                        approval.pull_request_number,
                        approval.role,
                        approval.github_review_id,
                    )
                    if authoritative:
                        connection.execute(
                            """DELETE FROM approvals
                               WHERE tenant=? AND repository=? AND pull_request_number=?
                               AND lower(role)=lower(?)
                               AND json_extract(record_json, '$.github_review_id')=?""",
                            identity,
                        )
                    elif connection.execute(
                        """SELECT 1 FROM approvals
                           WHERE tenant=? AND repository=? AND pull_request_number=?
                           AND lower(role)=lower(?)
                           AND json_extract(record_json, '$.github_review_id')=?""",
                        identity,
                    ).fetchone():
                        return
                connection.execute(
                    """INSERT OR IGNORE INTO approvals
                       (tenant, repository, pull_request_number, source_commit_sha,
                        approver, role, approved_at, record_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        _tenant_slug(tenant),
                        repository.casefold(),
                        approval.pull_request_number,
                        approval.source_commit_sha,
                        approval.approver.casefold(),
                        approval.role,
                        approval.approved_at.isoformat(),
                        approval.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot save approval record: {type(exc).__name__}") from exc

    def list_approvals(
        self,
        *,
        tenant: str,
        repository: str,
        pull_request_number: int | None = None,
    ) -> list[ApprovalRecord]:
        values: list[object] = [_tenant_slug(tenant), repository.casefold()]
        sql = "SELECT record_json FROM approvals WHERE tenant=? AND repository=?"
        if pull_request_number is not None:
            sql += " AND pull_request_number=?"
            values.append(pull_request_number)
        sql += " ORDER BY approved_at"
        rows = self._query_all(sql, tuple(values))
        return [ApprovalRecord.model_validate_json(row["record_json"]) for row in rows]

    def list_trace_links(self, *, tenant: str, repository: str | None = None) -> list[TraceLink]:
        if repository:
            rows = self._query_all(
                """SELECT record_json FROM trace_links
                   WHERE tenant=? AND repository=? ORDER BY rowid""",
                (_tenant_slug(tenant), repository.casefold()),
            )
        else:
            rows = self._query_all(
                "SELECT record_json FROM trace_links WHERE tenant=? ORDER BY rowid",
                (_tenant_slug(tenant),),
            )
        return [TraceLink.model_validate_json(row["record_json"]) for row in rows]

    def save_finding(self, finding: SecurityFinding) -> None:
        safe_title, title_findings = sanitize_text(finding.title)
        if title_findings:
            finding = SecurityFinding.model_validate(
                {**finding.model_dump(mode="python"), "title": safe_title}
            )
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO findings (finding_id, tenant, repository, record_json)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(tenant, repository, finding_id)
                       DO UPDATE SET record_json=excluded.record_json""",
                    (
                        finding.finding_id,
                        _tenant_slug(finding.tenant),
                        finding.repository.casefold(),
                        finding.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot save security finding: {type(exc).__name__}") from exc

    def clear_unavailable_findings(
        self,
        *,
        tenant: str,
        repository: str,
        source: str,
    ) -> int:
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """DELETE FROM findings
                       WHERE tenant=? AND repository=? AND finding_id=?""",
                    (
                        _tenant_slug(tenant),
                        repository.casefold(),
                        f"unavailable:{source}",
                    ),
                )
                deleted = cursor.rowcount
                connection.commit()
                return deleted
        except sqlite3.Error as exc:
            raise StoreError(
                f"cannot reconcile security source status: {type(exc).__name__}"
            ) from exc

    def register_repository(self, registration: RepositoryRegistration) -> None:
        tenant = _tenant_slug(registration.tenant)
        repository = registration.repository.casefold()
        existing = self._query_one(
            "SELECT record_json FROM repositories WHERE tenant=? AND repository=?",
            (tenant, repository),
        )
        if existing is not None:
            current = RepositoryRegistration.model_validate_json(existing["record_json"])
            if current.audit_repository is not None and registration.audit_repository not in {
                None,
                current.audit_repository,
            }:
                raise StoreError("audit repository mapping cannot be silently changed")
            registration = RepositoryRegistration.model_validate(
                {
                    **registration.model_dump(mode="python"),
                    "audit_repository": registration.audit_repository or current.audit_repository,
                    "onboarded_at": current.onboarded_at,
                    "last_archive_at": current.last_archive_at or registration.last_archive_at,
                    "offboarded_at": None
                    if registration.enabled
                    else registration.offboarded_at or current.offboarded_at,
                }
            )
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO repositories (tenant, repository, record_json)
                       VALUES (?, ?, ?)
                       ON CONFLICT(tenant, repository) DO UPDATE
                       SET record_json=excluded.record_json""",
                    (tenant, repository, registration.model_dump_json()),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot register repository: {type(exc).__name__}") from exc

    def save_validation_report(self, report: ValidationReport, *, tenant: str) -> None:
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO validation_reports
                       (tenant, repository, checked_at, snapshot_id, record_json)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(tenant, repository, snapshot_id)
                       DO UPDATE SET checked_at=excluded.checked_at,
                       record_json=excluded.record_json""",
                    (
                        _tenant_slug(tenant),
                        report.repository.casefold(),
                        report.checked_at.isoformat(),
                        report.snapshot_id,
                        report.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot save validation report: {type(exc).__name__}") from exc

    def list_validation_reports(
        self, *, tenant: str, repository: str | None = None
    ) -> list[ValidationReport]:
        values: list[object] = [_tenant_slug(tenant)]
        sql = "SELECT record_json FROM validation_reports WHERE tenant=?"
        if repository:
            sql += " AND repository=?"
            values.append(repository.casefold())
        sql += " ORDER BY checked_at"
        rows = self._query_all(sql, tuple(values))
        return [ValidationReport.model_validate_json(row["record_json"]) for row in rows]

    def import_historical_validation_claim(
        self,
        report: ValidationReport,
        *,
        snapshot: EvidenceSnapshot,
        content: bytes,
        audit_repository: str,
        archive_commit: str,
    ) -> None:
        if (
            report.snapshot_id != snapshot.snapshot_id
            or report.repository.casefold() != snapshot.source.repository.casefold()
            or report.final_head_sha != snapshot.source.commit_sha
            or report.source_tree_hash != snapshot.metadata.get("source_tree_hash")
        ):
            raise StoreError("historical validation claim does not match its snapshot")
        scan_for_secrets([content])
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT OR IGNORE INTO historical_validation_claims
                       (tenant, repository, snapshot_id, digest, audit_repository,
                        archive_commit, record_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        _tenant_slug(snapshot.source.repository.split("/", 1)[0]),
                        snapshot.source.repository.casefold(),
                        snapshot.snapshot_id,
                        hashlib.sha256(content).hexdigest(),
                        audit_repository,
                        archive_commit,
                        report.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(
                f"cannot store historical validation claim: {type(exc).__name__}"
            ) from exc

    def list_historical_validation_claims(self, *, tenant: str) -> list[dict[str, object]]:
        rows = self._query_all(
            """SELECT audit_repository, archive_commit, record_json
               FROM historical_validation_claims WHERE tenant=? ORDER BY snapshot_id, digest""",
            (_tenant_slug(tenant),),
        )
        claims: list[dict[str, object]] = []
        for row in rows:
            report = ValidationReport.model_validate_json(row["record_json"])
            claims.append({
                "audit_repository": row["audit_repository"],
                "archive_commit": row["archive_commit"],
                "trust": "unverified",
                "repository": report.repository,
                "snapshot_id": report.snapshot_id,
                "checked_at": report.checked_at.isoformat(),
                "reported_valid": report.valid,
                "finding_count": len(report.findings),
            })
        return claims

    def get_registration(self, *, tenant: str, repository: str) -> RepositoryRegistration:
        row = self._query_one(
            "SELECT record_json FROM repositories WHERE tenant=? AND repository=?",
            (_tenant_slug(tenant), repository.casefold()),
        )
        if row is None:
            raise StoreError("repository is not onboarded in this tenant")
        return RepositoryRegistration.model_validate_json(row["record_json"])

    def list_registrations(self, *, tenant: str) -> list[RepositoryRegistration]:
        rows = self._query_all(
            "SELECT record_json FROM repositories WHERE tenant=? ORDER BY repository",
            (_tenant_slug(tenant),),
        )
        return [RepositoryRegistration.model_validate_json(row["record_json"]) for row in rows]

    def list_findings(self, *, tenant: str, repository: str | None = None) -> list[SecurityFinding]:
        if repository:
            rows = self._query_all(
                """SELECT record_json FROM findings
                   WHERE tenant=? AND repository=? ORDER BY finding_id""",
                (_tenant_slug(tenant), repository.casefold()),
            )
        else:
            rows = self._query_all(
                """SELECT record_json FROM findings WHERE tenant=?
                   ORDER BY repository, finding_id""",
                (_tenant_slug(tenant),),
            )
        return [SecurityFinding.model_validate_json(row["record_json"]) for row in rows]

    def record_operation(self, record: OperationRecord) -> None:
        existing = self._query_one(
            "SELECT tenant, repository FROM operations WHERE operation_id=?",
            (record.operation_id,),
        )
        if existing is not None and (
            existing["tenant"] != _tenant_slug(record.tenant)
            or existing["repository"] != record.repository.casefold()
        ):
            raise StoreError("operation identifier already belongs to another tenant")
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO operations (operation_id, tenant, repository, record_json)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(operation_id) DO UPDATE SET record_json=excluded.record_json""",
                    (
                        record.operation_id,
                        _tenant_slug(record.tenant),
                        record.repository.casefold(),
                        record.model_dump_json(),
                    ),
                )
        except sqlite3.Error as exc:
            raise StoreError(f"cannot record operation: {type(exc).__name__}") from exc

    def offboard_repository(
        self, *, tenant: str, repository: str, at: datetime | None = None
    ) -> RepositoryRegistration:
        registration = self.get_registration(tenant=tenant, repository=repository)
        updated = RepositoryRegistration.model_validate(
            {
                **registration.model_dump(mode="python"),
                "enabled": False,
                "offboarded_at": at or _utcnow(),
            }
        )
        self.register_repository(updated)
        return updated

    def incomplete_operations(
        self, *, tenant: str, repository: str | None = None
    ) -> list[OperationRecord]:
        if repository:
            rows = self._query_all(
                """SELECT record_json FROM operations
                   WHERE tenant=? AND repository=? ORDER BY rowid""",
                (_tenant_slug(tenant), repository.casefold()),
            )
        else:
            rows = self._query_all(
                "SELECT record_json FROM operations WHERE tenant=? ORDER BY rowid",
                (_tenant_slug(tenant),),
            )
        records = [OperationRecord.model_validate_json(row["record_json"]) for row in rows]
        return [record for record in records if record.state in {"pending", "running", "failed"}]

    def retention_candidates(
        self,
        policy: EffectivePolicy,
        *,
        now: datetime | None = None,
        tenant: str | None = None,
        repository: str | None = None,
    ) -> list[EvidenceSnapshot]:
        current = now or _utcnow()
        candidates = []
        for snapshot in self.list_snapshots(tenant=tenant, repository=repository):
            if snapshot.protected or (policy.retention.protect_active and snapshot.active):
                continue
            category_field = f"{snapshot.category}_days"
            if category_field in policy.retention.model_fields_set:
                days = getattr(policy.retention, category_field)
            elif "days" in policy.retention.model_fields_set:
                days = policy.retention.days
            else:
                days = getattr(policy.retention, category_field)
            if snapshot.generated_at + timedelta(days=days) <= current:
                candidates.append(snapshot)
        return candidates

    def set_snapshot_protection(
        self,
        snapshot_id: str,
        *,
        tenant: str,
        repository: str,
        protected: bool,
    ) -> EvidenceSnapshot:
        snapshot = self.get_snapshot(
            snapshot_id,
            tenant=tenant,
            repository=repository,
        )
        updated = EvidenceSnapshot.model_validate(
            {
                **snapshot.model_dump(mode="python"),
                "protected": protected,
            }
        )
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """UPDATE snapshots
                       SET protected=?, manifest_json=?
                       WHERE snapshot_id=? AND tenant=? AND repository=?""",
                    (
                        int(protected),
                        _json_text(updated.model_dump(mode="json")),
                        snapshot_id,
                        _tenant_slug(tenant),
                        repository.casefold(),
                    ),
                )
                if cursor.rowcount != 1:
                    raise StoreError("snapshot disappeared while changing protection")
        except sqlite3.Error as exc:
            raise StoreError(f"cannot update snapshot protection: {type(exc).__name__}") from exc
        return updated

    def delete_snapshots(
        self,
        snapshot_ids: Iterable[str],
        *,
        tenant: str,
        repository: str,
        protect_active: bool = True,
    ) -> int:
        ids = sorted(set(snapshot_ids))
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                active_filter = " AND active=0" if protect_active else ""
                cursor = connection.execute(
                    f"""DELETE FROM snapshots WHERE tenant=? AND repository=?
                         AND protected=0{active_filter} AND snapshot_id IN ({placeholders})""",  # noqa: S608 - placeholders are generated per ID count.
                    [_tenant_slug(tenant), repository.casefold(), *ids],
                )
                deleted = cursor.rowcount
                connection.commit()
        except sqlite3.Error as exc:
            raise StoreError(f"cannot prune snapshots: {type(exc).__name__}") from exc
        return deleted

    def garbage_collect(
        self, *, grace_period: timedelta = timedelta(days=1), now: datetime | None = None
    ) -> int:
        cutoff = (now or _utcnow()) - grace_period
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                live = {
                    row["sha256"]
                    for row in connection.execute("SELECT DISTINCT sha256 FROM snapshot_objects")
                }
                removed = 0
                for prefix in self.objects.iterdir():
                    if prefix.is_symlink():
                        prefix.unlink()
                        removed += 1
                        continue
                    if not prefix.is_dir():
                        continue
                    for path in prefix.iterdir():
                        if path.is_symlink() or (
                            path.is_file()
                            and path.name not in live
                            and datetime.fromtimestamp(path.stat().st_mtime, UTC) <= cutoff
                        ):
                            path.unlink()
                            removed += 1
                connection.commit()
                return removed
        except (OSError, sqlite3.Error) as exc:
            raise StoreError(f"object reconciliation failed: {type(exc).__name__}") from exc

    def storage_bytes(self, *, tenant: str | None = None, repository: str | None = None) -> int:
        snapshots = self.list_snapshots(tenant=tenant, repository=repository)
        hashes = {artifact.sha256 for snapshot in snapshots for artifact in snapshot.artifacts}
        total = 0
        for digest in hashes:
            path = self.objects / digest[:2] / digest
            if path.exists():
                total += path.stat().st_size
        return total

    def search(
        self, query: str, *, tenant: str, repository: str | None = None
    ) -> list[dict[str, str]]:
        needle = query.casefold()
        matches = []
        for snapshot in self.list_snapshots(tenant=tenant, repository=repository):
            metadata_text = _json_text(snapshot.model_dump(mode="json"))
            if needle in metadata_text.casefold():
                matches.append(
                    {
                        "snapshot_id": snapshot.snapshot_id,
                        "repository": snapshot.source.repository,
                        "commit_sha": snapshot.source.commit_sha,
                        "generated_at": snapshot.generated_at.isoformat(),
                        "evidence": "snapshot metadata matched query",
                    }
                )
                continue
            for artifact in snapshot.artifacts:
                content = self.get_object(artifact.sha256).decode("utf-8", errors="replace")
                if needle in content.casefold():
                    matches.append(
                        {
                            "snapshot_id": snapshot.snapshot_id,
                            "repository": snapshot.source.repository,
                            "commit_sha": snapshot.source.commit_sha,
                            "generated_at": snapshot.generated_at.isoformat(),
                            "evidence": f"artifact {artifact.path} matched query",
                        }
                    )
                    break
        return matches

    def _query_one(self, sql: str, values: tuple[object, ...]) -> sqlite3.Row | None:
        try:
            with self._connect() as connection:
                return connection.execute(sql, values).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"archive index query failed: {type(exc).__name__}") from exc

    def _query_all(self, sql: str, values: tuple[object, ...]) -> list[sqlite3.Row]:
        try:
            with self._connect() as connection:
                return connection.execute(sql, values).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"archive index query failed: {type(exc).__name__}") from exc


def artifact_kind_for_path(path: str) -> ArtifactKind:
    artifact_path = Path(path)
    name = artifact_path.stem.casefold()
    if "security-plans" in (part.casefold() for part in artifact_path.parts):
        return ArtifactKind.SECURITY
    if name.endswith("-plan-critique"):
        return ArtifactKind.IMPLEMENTATION
    if name.endswith("-changes"):
        return ArtifactKind.IMPLEMENTATION_SUMMARY
    if name.endswith("-review"):
        return ArtifactKind.REVIEW
    bounded_name = f"_{re.sub(r'[^a-z0-9]+', '_', name).strip('_')}_"
    canonical = (
        ("work_item", ArtifactKind.WORK_ITEM),
        ("requirement", ArtifactKind.WORK_ITEM),
        ("requirements", ArtifactKind.WORK_ITEM),
        ("plan", ArtifactKind.PLAN),
        ("research", ArtifactKind.RESEARCH),
        ("architecture", ArtifactKind.ARCHITECTURE),
        ("adr", ArtifactKind.ARCHITECTURE),
        ("review", ArtifactKind.REVIEW),
        ("security", ArtifactKind.SECURITY),
        ("tests", ArtifactKind.TESTS),
        ("test", ArtifactKind.TESTS),
        ("approval", ArtifactKind.APPROVAL),
        ("release", ArtifactKind.RELEASE),
        ("exception", ArtifactKind.EXCEPTION),
        ("operation", ArtifactKind.OPERATION),
        ("implementation_summary", ArtifactKind.IMPLEMENTATION_SUMMARY),
        ("summary", ArtifactKind.IMPLEMENTATION_SUMMARY),
        ("implementation", ArtifactKind.IMPLEMENTATION_SUMMARY),
    )
    for token, kind in canonical:
        if f"_{token}_" in bounded_name:
            return kind
    return ArtifactKind.IMPLEMENTATION


def _atomic_write(path: Path, content: bytes, *, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists() and path.is_symlink():
        raise StoreError("refusing to replace a symbolic link")
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp_name = Path(temp.name)
            os.chmod(temp_name, mode)
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_name, path)
    except OSError as exc:
        if "temp_name" in locals():
            temp_name.unlink(missing_ok=True)
        raise StoreError(f"atomic file write failed: {exc.strerror}") from exc
