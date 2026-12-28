"""Local transactional snapshot ledger; not a publication authorization boundary."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

Source = Literal["foundry", "otel", "github", "m365"]
APPLICATION_ID = 1179537232
MAX_INLINE_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_RECOVERY_BYTES = 64 * 1024 * 1024
MAX_RECOVERY_WINDOWS = 1000


@dataclass(frozen=True)
class Snapshot:
    source: Source
    partition_id: str
    start: datetime
    end: datetime
    revision: int
    artifact_id: str
    row_count: int


@dataclass(frozen=True)
class CollectionAttempt:
    attempt_id: str
    source: Source
    partition_id: str
    start: datetime
    end: datetime
    status: Literal["complete", "denied", "incomplete", "failed"]
    artifact_id: str | None = None


@dataclass(frozen=True)
class CollectionHealth:
    latest_attempt: CollectionAttempt | None
    last_success: CollectionAttempt | None
    state: Literal["available", "stale", "unavailable"]


def _uuid(value: str, name: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ValueError(f"{name} must be a UUID") from None


def _time(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("snapshot timestamps must include a timezone")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


class SnapshotLedger:
    """Track caller-certified complete snapshots in a local SQLite database.

    External artifacts must exist before recording. Inline artifacts are committed
    with their metadata. Neither path verifies completeness or authorization.
    SQLite coordinates only clients of this local DB.
    """

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise ValueError("unsupported snapshot ledger schema version")
            application_id = db.execute("PRAGMA application_id").fetchone()[0]
            if version == 0:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if tables or application_id:
                    raise ValueError("snapshot ledger requires an empty database")
            elif application_id != APPLICATION_ID:
                raise ValueError("database is not a snapshot ledger")
            else:
                columns = db.execute("PRAGMA table_info(snapshots)").fetchall()
                expected = (
                    ("source", "TEXT", 1, 1),
                    ("partition_id", "TEXT", 1, 2),
                    ("start_utc", "TEXT", 1, 3),
                    ("end_utc", "TEXT", 1, 4),
                    ("revision", "INTEGER", 1, 5),
                    ("artifact_id", "TEXT", 1, 0),
                    ("row_count", "INTEGER", 1, 0),
                )
                if tuple((row[1], row[2], row[3], row[5]) for row in columns) != expected:
                    raise ValueError("snapshot ledger schema is invalid")
                indexes = db.execute("PRAGMA index_list(snapshots)").fetchall()
                unique_keys = {
                    tuple(
                        row[0]
                        for row in db.execute(
                            "SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index[1],)
                        )
                    )
                    for index in indexes
                    if index[2] == 1
                }
                if ("artifact_id",) not in unique_keys:
                    raise ValueError("snapshot ledger schema is invalid")
                if version >= 2:
                    columns = db.execute("PRAGMA table_info(inline_artifacts)").fetchall()
                    if tuple((row[1], row[2], row[3], row[5]) for row in columns) != (
                        ("artifact_id", "TEXT", 1, 1),
                        ("payload", "BLOB", 1, 0),
                    ):
                        raise ValueError("snapshot ledger schema is invalid")
                if version == 3:
                    columns = db.execute("PRAGMA table_info(collection_attempts)").fetchall()
                    if tuple((row[1], row[2], row[3], row[5]) for row in columns) != (
                        ("sequence", "INTEGER", 0, 1),
                        ("attempt_id", "TEXT", 1, 0),
                        ("source", "TEXT", 1, 0),
                        ("partition_id", "TEXT", 1, 0),
                        ("start_utc", "TEXT", 1, 0),
                        ("end_utc", "TEXT", 1, 0),
                        ("status", "TEXT", 1, 0),
                        ("artifact_id", "TEXT", 0, 0),
                    ):
                        raise ValueError("snapshot ledger schema is invalid")
                    indexes = db.execute("PRAGMA index_list(collection_attempts)").fetchall()
                    unique_keys = {
                        tuple(
                            row[0]
                            for row in db.execute(
                                "SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index[1],)
                            )
                        )
                        for index in indexes
                        if index[2] == 1
                    }
                    if ("attempt_id",) not in unique_keys:
                        raise ValueError("snapshot ledger schema is invalid")
            db.execute("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    source TEXT NOT NULL,
                    partition_id TEXT NOT NULL,
                    start_utc TEXT NOT NULL,
                    end_utc TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    artifact_id TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    PRIMARY KEY (source, partition_id, start_utc, end_utc, revision),
                    UNIQUE (artifact_id)
                )
            """)
            if version in (0, 1):
                db.execute("""
                    CREATE TABLE inline_artifacts (
                        artifact_id TEXT NOT NULL PRIMARY KEY,
                        payload BLOB NOT NULL
                    )
                """)
            if version in (0, 1, 2):
                db.execute("""
                    CREATE TABLE collection_attempts (
                        sequence INTEGER PRIMARY KEY,
                        attempt_id TEXT NOT NULL UNIQUE,
                        source TEXT NOT NULL,
                        partition_id TEXT NOT NULL,
                        start_utc TEXT NOT NULL,
                        end_utc TEXT NOT NULL,
                        status TEXT NOT NULL,
                        artifact_id TEXT
                    )
                """)
                db.execute("""
                    CREATE INDEX collection_attempts_scope_sequence
                    ON collection_attempts(source, partition_id, sequence)
                """)
                db.execute("""
                    CREATE INDEX collection_attempts_scope_status_sequence
                    ON collection_attempts(source, partition_id, status, sequence)
                """)
            if version == 0:
                db.execute("PRAGMA application_id = 1179537232")
            if version in (0, 1, 2):
                db.execute("PRAGMA user_version = 3")

    @staticmethod
    def _values(snapshot: Snapshot) -> tuple[str, str, str, str]:
        if snapshot.source not in ("foundry", "otel", "github", "m365"):
            raise ValueError("unsupported source")
        partition = _uuid(snapshot.partition_id, "partition_id")
        artifact = _uuid(snapshot.artifact_id, "artifact_id")
        start, end = _time(snapshot.start), _time(snapshot.end)
        if start >= end:
            raise ValueError("snapshot window must be nonempty")
        if type(snapshot.revision) is not int or not 1 <= snapshot.revision <= 2**63 - 1:
            raise ValueError("revision must be a positive signed 64-bit integer")
        if type(snapshot.row_count) is not int or not 0 <= snapshot.row_count <= 2**63 - 1:
            raise ValueError("row_count must be a nonnegative signed 64-bit integer")
        return partition, artifact, start, end

    @staticmethod
    def _record(
        db: sqlite3.Connection, snapshot: Snapshot, values: tuple[str, str, str, str]
    ) -> bool:
        partition, artifact, start, end = values
        overlaps = db.execute(
            """SELECT start_utc, end_utc, revision, artifact_id, row_count
               FROM snapshots
               WHERE source = ? AND partition_id = ?
                 AND start_utc < ? AND end_utc > ?
               ORDER BY revision""",
            (snapshot.source, partition, end, start),
        ).fetchall()
        if any(row[0] != start or row[1] != end for row in overlaps):
            raise ValueError("snapshot overlaps a different window")
        for _, _, revision, existing_artifact, existing_count in overlaps:
            if revision == snapshot.revision:
                if existing_artifact == artifact and existing_count == snapshot.row_count:
                    return False
                raise ValueError("snapshot revision conflicts with an existing artifact")
        if snapshot.revision != (overlaps[-1][2] + 1 if overlaps else 1):
            raise ValueError("snapshot revision must follow the latest revision")
        if (
            db.execute("SELECT 1 FROM snapshots WHERE artifact_id = ?", (artifact,)).fetchone()
            is not None
        ):
            raise ValueError("artifact is already assigned to another snapshot")
        db.execute(
            "INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                snapshot.source,
                partition,
                start,
                end,
                snapshot.revision,
                artifact,
                snapshot.row_count,
            ),
        )
        return True

    def record(self, snapshot: Snapshot) -> bool:
        """Record an externally stored snapshot; return False for an identical replay."""
        values = self._values(snapshot)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._record(db, snapshot, values)

    def record_inline(self, snapshot: Snapshot, payload: bytes) -> bool:
        """Commit a bounded opaque artifact and snapshot metadata atomically.

        Callers must independently minimize and protect payloads and verify the
        source result, row count, scope and artifact encoding before this call.
        """
        values = self._values(snapshot)
        if type(payload) is not bytes:
            raise TypeError("artifact payload must be bytes")
        if len(payload) > MAX_INLINE_ARTIFACT_BYTES:
            raise ValueError("artifact payload exceeds size limit")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._record_inline(db, snapshot, values, payload)

    @classmethod
    def _record_inline(
        cls,
        db: sqlite3.Connection,
        snapshot: Snapshot,
        values: tuple[str, str, str, str],
        payload: bytes,
    ) -> bool:
        artifact = values[1]
        created = cls._record(db, snapshot, values)
        if created:
            db.execute("INSERT INTO inline_artifacts VALUES (?, ?)", (artifact, payload))
        else:
            row = db.execute(
                "SELECT payload FROM inline_artifacts WHERE artifact_id = ?", (artifact,)
            ).fetchone()
            if row is None:
                raise ValueError("snapshot references an external artifact")
            if row[0] != payload:
                raise ValueError("artifact replay conflicts with existing payload")
        return created

    def record_inline_with_attempt(
        self, snapshot: Snapshot, payload: bytes, attempt: CollectionAttempt
    ) -> tuple[bool, bool]:
        """Commit a complete outcome and its bounded inline snapshot atomically."""
        snapshot_values = self._values(snapshot)
        attempt_values = self._attempt_values(attempt)
        if type(payload) is not bytes:
            raise TypeError("artifact payload must be bytes")
        if len(payload) > MAX_INLINE_ARTIFACT_BYTES:
            raise ValueError("artifact payload exceeds size limit")
        partition, artifact, start, end = snapshot_values
        if attempt_values[1:] != (snapshot.source, partition, start, end, "complete", artifact):
            raise ValueError("attempt must match the complete snapshot")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            snapshot_created = self._record_inline(db, snapshot, snapshot_values, payload)
            attempt_created = self._record_attempt(db, attempt_values)
            return snapshot_created, attempt_created

    def read_inline(self, artifact_id: str) -> bytes:
        """Read an immutable inline artifact, or raise KeyError if not stored here."""
        artifact = _uuid(artifact_id, "artifact_id")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT payload FROM inline_artifacts WHERE artifact_id = ?", (artifact,)
            ).fetchone()
        if row is None:
            raise KeyError("inline artifact not found")
        if type(row[0]) is not bytes:
            raise ValueError("invalid inline artifact payload")
        return row[0]

    def get(self, artifact_id: str) -> Snapshot:
        """Return the snapshot referencing an artifact ID, or raise KeyError."""
        artifact = _uuid(artifact_id, "artifact_id")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT source, partition_id, start_utc, end_utc, revision, row_count
                   FROM snapshots WHERE artifact_id = ?""",
                (artifact,),
            ).fetchone()
        if row is None:
            raise KeyError("snapshot not found")
        source, partition, start, end, revision, count = row
        snapshot = Snapshot(
            source,
            partition,
            datetime.fromisoformat(start),
            datetime.fromisoformat(end),
            revision,
            artifact,
            count,
        )
        self._values(snapshot)
        return snapshot

    def latest(self, source: Source, partition_id: str) -> tuple[Snapshot, ...]:
        """Return the latest revision of each completed window, in time order."""
        if source not in ("foundry", "otel", "github", "m365"):
            raise ValueError("unsupported source")
        partition = _uuid(partition_id, "partition_id")
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute(
                """SELECT s.start_utc, s.end_utc, s.revision, s.artifact_id, s.row_count
                   FROM snapshots AS s
                   WHERE s.source = ? AND s.partition_id = ?
                     AND s.revision = (
                         SELECT MAX(t.revision) FROM snapshots AS t
                         WHERE t.source = s.source AND t.partition_id = s.partition_id
                           AND t.start_utc = s.start_utc AND t.end_utc = s.end_utc
                     )
                   ORDER BY s.start_utc""",
                (source, partition),
            ).fetchall()
        return tuple(
            Snapshot(
                source,
                partition,
                datetime.fromisoformat(start),
                datetime.fromisoformat(end),
                revision,
                artifact,
                count,
            )
            for start, end, revision, artifact, count in rows
        )

    def contiguous_end(self, source: Source, partition_id: str, start: datetime) -> datetime:
        """Find the end of recorded adjacent windows starting at an exact boundary.

        This is only a local view of caller-certified snapshots, not proof of
        source completeness or an authorization to publish them.
        """
        cursor = datetime.fromisoformat(_time(start))
        for snapshot in self.latest(source, partition_id):
            if snapshot.end <= cursor:
                continue
            if snapshot.start < cursor:
                raise ValueError("checkpoint anchor falls inside a snapshot window")
            if snapshot.start != cursor:
                break
            cursor = snapshot.end
        return cursor

    def read_inline_range(
        self, source: Source, partition_id: str, start: datetime, end: datetime
    ) -> tuple[tuple[Snapshot, bytes], ...]:
        """Read latest revisions for an exact, contiguous range in one read transaction.

        This is a bounded local snapshot, not evidence of source completeness,
        authorization, event deduplication, or a distributed recovery protocol.
        """
        if source not in ("foundry", "otel", "github", "m365"):
            raise ValueError("unsupported source")
        partition = _uuid(partition_id, "partition_id")
        lower, upper = _time(start), _time(end)
        if lower >= upper:
            raise ValueError("recovery range must be nonempty")
        uri = Path(self.path).absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db, db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT s.start_utc, s.end_utc, s.revision, s.artifact_id, s.row_count
                   FROM snapshots AS s
                   WHERE s.source = ? AND s.partition_id = ?
                     AND s.end_utc > ? AND s.start_utc < ?
                     AND s.revision = (
                         SELECT MAX(t.revision) FROM snapshots AS t
                         WHERE t.source = s.source AND t.partition_id = s.partition_id
                           AND t.start_utc = s.start_utc AND t.end_utc = s.end_utc
                     )
                   ORDER BY s.start_utc LIMIT ?""",
                (source, partition, lower, upper, MAX_RECOVERY_WINDOWS + 1),
            ).fetchall()
            if len(rows) > MAX_RECOVERY_WINDOWS:
                raise ValueError("recovery range exceeds window limit")
            cursor = lower
            total = 0
            recovered = []
            for window_start, window_end, revision, artifact, count in rows:
                snapshot = Snapshot(
                    source,
                    partition,
                    datetime.fromisoformat(window_start),
                    datetime.fromisoformat(window_end),
                    revision,
                    artifact,
                    count,
                )
                self._values(snapshot)
                if window_start != cursor or window_end > upper:
                    raise ValueError("recovery range is not exactly covered by contiguous windows")
                info = db.execute(
                    "SELECT typeof(payload), length(payload) FROM inline_artifacts "
                    "WHERE artifact_id = ?",
                    (artifact,),
                ).fetchone()
                if info is None:
                    raise KeyError("inline artifact not found")
                if info[0] != "blob" or not 0 <= info[1] <= MAX_INLINE_ARTIFACT_BYTES:
                    raise ValueError("invalid inline artifact payload")
                total += info[1]
                if total > MAX_RECOVERY_BYTES:
                    raise ValueError("recovery range exceeds byte limit")
                payload = db.execute(
                    "SELECT payload FROM inline_artifacts WHERE artifact_id = ?", (artifact,)
                ).fetchone()[0]
                if type(payload) is not bytes:
                    raise ValueError("invalid inline artifact payload")
                recovered.append((snapshot, payload))
                cursor = window_end
            if cursor != upper:
                raise ValueError("recovery range is not exactly covered by contiguous windows")
            return tuple(recovered)

    @staticmethod
    def _attempt_values(
        attempt: CollectionAttempt,
    ) -> tuple[str, str, str, str, str, str, str | None]:
        attempt_id = _uuid(attempt.attempt_id, "attempt_id")
        if UUID(attempt_id).int == 0:
            raise ValueError("attempt_id must not be nil")
        if attempt.source not in ("foundry", "otel", "github", "m365"):
            raise ValueError("unsupported source")
        partition = _uuid(attempt.partition_id, "partition_id")
        start, end = _time(attempt.start), _time(attempt.end)
        if start >= end:
            raise ValueError("attempt window must be nonempty")
        if attempt.status not in ("complete", "denied", "incomplete", "failed"):
            raise ValueError("unsupported collection status")
        if attempt.status == "complete":
            artifact = _uuid(attempt.artifact_id, "artifact_id")
        elif attempt.artifact_id is not None:
            raise ValueError("noncomplete attempts cannot reference an artifact")
        else:
            artifact = None
        return attempt_id, attempt.source, partition, start, end, attempt.status, artifact

    @staticmethod
    def _record_attempt(
        db: sqlite3.Connection, values: tuple[str, str, str, str, str, str, str | None]
    ) -> bool:
        attempt_id, source, partition, start, end, _, artifact = values
        existing = db.execute(
            """SELECT attempt_id, source, partition_id, start_utc, end_utc, status, artifact_id
               FROM collection_attempts WHERE attempt_id = ?""",
            (attempt_id,),
        ).fetchone()
        if existing is not None:
            if existing != values:
                raise ValueError("attempt ID conflicts with existing outcome")
            return False
        if artifact is not None:
            snapshot = db.execute(
                """SELECT source, partition_id, start_utc, end_utc
                   FROM snapshots WHERE artifact_id = ?""",
                (artifact,),
            ).fetchone()
            if snapshot != (source, partition, start, end):
                raise ValueError("complete attempt requires a matching recorded snapshot")
        db.execute(
            """INSERT INTO collection_attempts
               (attempt_id, source, partition_id, start_utc, end_utc, status, artifact_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            values,
        )
        return True

    def record_attempt(self, attempt: CollectionAttempt) -> bool:
        """Record one local outcome; complete attempts must reference a stored snapshot.

        This is not a distributed run coordinator, freshness proof, source
        completeness check, approval or authorization decision.
        """
        values = self._attempt_values(attempt)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            return self._record_attempt(db, values)

    def collection_health(self, source: Source, partition_id: str) -> CollectionHealth:
        """Return the most recently recorded outcome and latest recorded success."""
        if source not in ("foundry", "otel", "github", "m365"):
            raise ValueError("unsupported source")
        partition = _uuid(partition_id, "partition_id")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            latest = db.execute(
                """SELECT attempt_id, start_utc, end_utc, status, artifact_id
                   FROM collection_attempts WHERE source = ? AND partition_id = ?
                   ORDER BY sequence DESC LIMIT 1""",
                (source, partition),
            ).fetchone()
            success = db.execute(
                """SELECT attempt_id, start_utc, end_utc, status, artifact_id
                   FROM collection_attempts WHERE source = ? AND partition_id = ?
                     AND status = 'complete' ORDER BY sequence DESC LIMIT 1""",
                (source, partition),
            ).fetchone()

            def decode(row) -> CollectionAttempt | None:
                if row is None:
                    return None
                attempt_id, start, end, status, artifact = row
                try:
                    attempt = CollectionAttempt(
                        attempt_id,
                        source,
                        partition,
                        datetime.fromisoformat(start),
                        datetime.fromisoformat(end),
                        status,
                        artifact,
                    )
                    values = self._attempt_values(attempt)
                except (ValueError, TypeError, AttributeError):
                    raise ValueError("invalid stored collection attempt") from None
                if values != (attempt_id, source, partition, start, end, status, artifact):
                    raise ValueError("invalid stored collection attempt")
                if artifact is not None:
                    snapshot = db.execute(
                        """SELECT source, partition_id, start_utc, end_utc
                           FROM snapshots WHERE artifact_id = ?""",
                        (artifact,),
                    ).fetchone()
                    if snapshot != (source, partition, start, end):
                        raise ValueError("stored attempt has no matching snapshot")
                return attempt

            last_attempt = decode(latest)
            last_success = decode(success)
        state = "unavailable" if last_success is None else "stale"
        if last_attempt is not None and last_attempt.status == "complete":
            state = "available"
        return CollectionHealth(last_attempt, last_success, state)
