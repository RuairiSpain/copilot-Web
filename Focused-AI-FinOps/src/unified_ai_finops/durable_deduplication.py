"""Local durable replay tracking for externally verified observation IDs."""

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

from .deduplication import SourceConflict, SourceKey
from .models import UsageObservation

APPLICATION_ID = 1179537233
MAX_BATCH = 10_000
MAX_SNAPSHOT_VARIANTS = 100_000
MAX_RECORD_BYTES = 64 * 1024


@dataclass(frozen=True)
class ReplayWrite:
    generation: int
    new_variants: int
    repeated_variants: int


@dataclass(frozen=True)
class ReplaySnapshot:
    generation: int
    observations: tuple[UsageObservation, ...]
    conflicts: tuple[SourceConflict, ...]


class DurableReplayStore:
    """Track unique variants in one SQLite database, not across machines.

    Only use source-native IDs independently verified to identify one attempt.
    A later conflict invalidates the previously accepted key in the next snapshot.
    Consumers must coordinate publication separately; the generation is not a lock.
    """

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            app_id = db.execute("PRAGMA application_id").fetchone()[0]
            if version == 0:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if tables or app_id:
                    raise ValueError("replay store requires an empty database")
                db.execute("""
                    CREATE TABLE variants (
                        id INTEGER PRIMARY KEY,
                        tenant TEXT NOT NULL,
                        resource TEXT NOT NULL,
                        source TEXT NOT NULL,
                        native_id TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        UNIQUE (tenant, resource, source, native_id, payload)
                    )
                """)
                db.execute("""
                    CREATE TABLE state (
                        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                        generation INTEGER NOT NULL CHECK (generation >= 0)
                    )
                """)
                db.execute("INSERT INTO state VALUES (1, 0)")
                db.execute("PRAGMA application_id = 1179537233")
                db.execute("PRAGMA user_version = 1")
            elif version != 1 or app_id != APPLICATION_ID:
                raise ValueError("unsupported replay store database")
            else:
                self._validate_schema(db)

    @staticmethod
    def _validate_schema(db: sqlite3.Connection) -> None:
        expected = {
            "variants": (
                ("id", "INTEGER", 0, 1),
                ("tenant", "TEXT", 1, 0),
                ("resource", "TEXT", 1, 0),
                ("source", "TEXT", 1, 0),
                ("native_id", "TEXT", 1, 0),
                ("payload", "TEXT", 1, 0),
            ),
            "state": (("singleton", "INTEGER", 0, 1), ("generation", "INTEGER", 1, 0)),
        }
        for table, columns in expected.items():
            actual = db.execute(f"PRAGMA table_info({table})").fetchall()
            if tuple((row[1], row[2], row[3], row[5]) for row in actual) != columns:
                raise ValueError("invalid replay store schema")
        indexes = db.execute("PRAGMA index_list(variants)").fetchall()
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
        if ("tenant", "resource", "source", "native_id", "payload") not in unique_keys:
            raise ValueError("invalid replay store schema")
        if db.execute("SELECT COUNT(*) FROM state WHERE singleton = 1").fetchone()[0] != 1:
            raise ValueError("invalid replay store state")

    def record(self, observations: Iterable[UsageObservation]) -> ReplayWrite:
        """Atomically persist a bounded batch of distinct variants and replays."""
        records: list[tuple[str, str, str, str, str]] = []
        for observation in observations:
            if len(records) >= MAX_BATCH:
                raise ValueError("replay batch exceeds record limit")
            if not isinstance(observation, UsageObservation):
                raise TypeError("expected UsageObservation")
            # Revalidation rejects invalid Pydantic model_copy(update=...) values.
            validated = UsageObservation.model_validate_json(observation.model_dump_json())
            canonical = validated.model_copy(
                update={"observed_at": validated.observed_at.astimezone(UTC)}
            )
            payload = canonical.model_dump_json()
            if len(payload.encode("utf-8")) > MAX_RECORD_BYTES:
                raise ValueError("replay record exceeds size limit")
            scope = canonical.scope
            records.append(
                (scope.tenant_id, scope.resource_id, scope.source, canonical.native_id, payload)
            )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            new = 0
            for record in records:
                cursor = db.execute(
                    """INSERT INTO variants (tenant, resource, source, native_id, payload)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT (tenant, resource, source, native_id, payload) DO NOTHING""",
                    record,
                )
                new += cursor.rowcount
            if new:
                if (
                    db.execute("SELECT COUNT(*) FROM variants").fetchone()[0]
                    > MAX_SNAPSHOT_VARIANTS
                ):
                    raise ValueError("replay store exceeds variant limit")
                cursor = db.execute(
                    """UPDATE state SET generation = generation + 1
                       WHERE singleton = 1 AND generation < 9223372036854775807"""
                )
                if cursor.rowcount != 1:
                    raise ValueError("invalid or exhausted replay store generation")
            row = db.execute("SELECT generation FROM state WHERE singleton = 1").fetchone()
            if row is None:
                raise ValueError("invalid replay store state")
            return ReplayWrite(row[0], new, len(records) - new)

    def snapshot(self) -> ReplaySnapshot:
        """Return one consistent bounded view; conflicting keys are never accepted."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN")
            row = db.execute("SELECT generation FROM state WHERE singleton = 1").fetchone()
            if row is None:
                raise ValueError("invalid replay store state")
            rows = db.execute(
                """SELECT tenant, resource, source, native_id, payload FROM variants
                   ORDER BY id LIMIT ?""",
                (MAX_SNAPSHOT_VARIANTS + 1,),
            ).fetchall()
        if len(rows) > MAX_SNAPSHOT_VARIANTS:
            raise ValueError("replay snapshot exceeds variant limit")
        grouped: dict[SourceKey, list[UsageObservation]] = {}
        for tenant, resource, source, native_id, payload in rows:
            observation = UsageObservation.model_validate_json(payload)
            key = SourceKey(tenant, resource, source, native_id)
            scope = observation.scope
            if (tenant, resource, source, native_id) != (
                scope.tenant_id,
                scope.resource_id,
                scope.source,
                observation.native_id,
            ):
                raise ValueError("replay store key does not match payload")
            grouped.setdefault(key, []).append(observation)
        accepted = tuple(records[0] for records in grouped.values() if len(records) == 1)
        conflicts = tuple(
            SourceConflict(key, tuple(records))
            for key, records in grouped.items()
            if len(records) > 1
        )
        return ReplaySnapshot(row[0], accepted, conflicts)
