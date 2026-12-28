import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest

from unified_ai_finops import ledger as ledger_module
from unified_ai_finops.ledger import CollectionAttempt, Snapshot, SnapshotLedger

NOW = datetime(2026, 12, 1, tzinfo=UTC)
PARTITION = "00000000-0000-0000-0000-000000000001"
ARTIFACT = "00000000-0000-0000-0000-000000000002"
CORRECTION = "00000000-0000-0000-0000-000000000003"


def snapshot(**changes):
    base = Snapshot("foundry", PARTITION, NOW, NOW + timedelta(hours=1), 1, ARTIFACT, 10)
    return replace(base, **changes)


def test_identical_replay_and_corrected_snapshot(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    assert ledger.record(snapshot())
    assert not ledger.record(snapshot())
    assert ledger.record(snapshot(revision=2, artifact_id=CORRECTION, row_count=11))
    reopened = SnapshotLedger(tmp_path / "ledger.db")
    assert reopened.latest("foundry", PARTITION) == (
        snapshot(revision=2, artifact_id=CORRECTION, row_count=11),
    )


def test_conflicts_and_overlapping_windows_fail_without_modification(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record(snapshot())
    with pytest.raises(ValueError, match="conflicts"):
        ledger.record(snapshot(row_count=11))
    with pytest.raises(ValueError, match="overlaps"):
        ledger.record(snapshot(start=NOW + timedelta(minutes=30), artifact_id=CORRECTION))
    with pytest.raises(ValueError, match="revision"):
        ledger.record(snapshot(revision=3, artifact_id=CORRECTION))
    assert ledger.latest("foundry", PARTITION) == (snapshot(),)


def test_adjacent_windows_and_other_partitions_are_independent(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record(snapshot())
    second = snapshot(
        start=NOW + timedelta(hours=1),
        end=NOW + timedelta(hours=2),
        artifact_id=CORRECTION,
    )
    assert ledger.record(second)
    assert ledger.latest("foundry", PARTITION) == (snapshot(), second)
    assert ledger.latest("m365", PARTITION) == ()


def test_contiguous_checkpoint_stops_at_gap_and_advances_when_filled(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record(snapshot())
    later = snapshot(
        start=NOW + timedelta(hours=2),
        end=NOW + timedelta(hours=3),
        artifact_id="00000000-0000-0000-0000-000000000004",
    )
    ledger.record(later)
    assert ledger.contiguous_end("foundry", PARTITION, NOW) == NOW + timedelta(hours=1)
    ledger.record(
        snapshot(
            start=NOW + timedelta(hours=1),
            end=NOW + timedelta(hours=2),
            artifact_id=CORRECTION,
        )
    )
    assert ledger.contiguous_end("foundry", PARTITION, NOW) == later.end
    assert ledger.contiguous_end("m365", PARTITION, NOW) == NOW
    with pytest.raises(ValueError, match="inside"):
        ledger.contiguous_end("foundry", PARTITION, NOW + timedelta(minutes=30))
    with pytest.raises(ValueError, match="timezone"):
        ledger.contiguous_end("foundry", PARTITION, NOW.replace(tzinfo=None))


def test_concurrent_replay_has_one_winner(tmp_path):
    path = tmp_path / "ledger.db"
    SnapshotLedger(path)
    barrier = Barrier(2)

    def worker():
        ledger = SnapshotLedger(path)
        barrier.wait(timeout=5)
        return ledger.record(snapshot())

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [False, True]


def test_utc_window_order_and_counter_validation(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0)
    end = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
    assert ledger.record(snapshot(start=start, end=end))
    with pytest.raises(ValueError, match="nonempty"):
        ledger.record(snapshot(start=end, end=start, artifact_id=CORRECTION))
    with pytest.raises(ValueError, match="row_count"):
        ledger.record(snapshot(row_count=True))


def test_unknown_schema_version_is_not_opened(tmp_path):
    path = tmp_path / "ledger.db"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 4")
    with pytest.raises(ValueError, match="schema version"):
        SnapshotLedger(path)


def test_unrelated_database_is_not_adopted(tmp_path):
    path = tmp_path / "ledger.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    with pytest.raises(ValueError, match="empty database"):
        SnapshotLedger(path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0


def test_missing_table_is_not_silently_recreated(tmp_path):
    path = tmp_path / "ledger.db"
    SnapshotLedger(path)
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE snapshots")
    with pytest.raises(ValueError, match="schema is invalid"):
        SnapshotLedger(path)


def test_connections_close_after_success_and_failure(tmp_path, monkeypatch):
    original_connect = sqlite3.connect
    connections = []

    class TrackedConnection(sqlite3.Connection):
        closed = False

        def close(self):
            self.closed = True
            super().close()

    def connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs, factory=TrackedConnection)
        connections.append(connection)
        return connection

    monkeypatch.setattr(ledger_module.sqlite3, "connect", connect)
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record(snapshot())
    ledger.latest("foundry", PARTITION)
    with pytest.raises(ValueError, match="conflicts"):
        ledger.record(snapshot(row_count=11))
    assert len(connections) == 4
    assert all(connection.closed for connection in connections)


def test_inline_snapshot_replay_and_conflicting_payload(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    assert ledger.record_inline(snapshot(), b'{"rows":[]}')
    assert not ledger.record_inline(snapshot(), b'{"rows":[]}')
    with pytest.raises(ValueError, match="payload"):
        ledger.record_inline(snapshot(), b'{"rows":[1]}')
    reopened = SnapshotLedger(path)
    assert reopened.read_inline(ARTIFACT) == b'{"rows":[]}'
    assert reopened.latest("foundry", PARTITION) == (snapshot(),)


def test_inline_artifact_failure_rolls_back_snapshot_and_checkpoint(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    with sqlite3.connect(path) as db:
        db.execute("""
            CREATE TRIGGER reject_artifact BEFORE INSERT ON inline_artifacts
            BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="simulated write failure"):
        ledger.record_inline(snapshot(), b"test")
    assert ledger.latest("foundry", PARTITION) == ()
    assert ledger.contiguous_end("foundry", PARTITION, NOW) == NOW
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_external_snapshot_cannot_be_retroactively_given_inline_bytes(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record(snapshot())
    with pytest.raises(ValueError, match="external artifact"):
        ledger.record_inline(snapshot(), b"unverified")
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)
    assert ledger.latest("foundry", PARTITION) == (snapshot(),)


def test_artifact_identifier_cannot_be_reused_across_sources(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record_inline(snapshot(), b"original")
    with pytest.raises(ValueError, match="already assigned"):
        ledger.record_inline(snapshot(source="github"), b"different")
    assert ledger.latest("github", PARTITION) == ()
    assert ledger.read_inline(ARTIFACT) == b"original"


def test_invalid_inline_payload_type_is_not_returned_as_bytes(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    ledger.record_inline(snapshot(), b"test")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE inline_artifacts SET payload = 'not a blob'")
    with pytest.raises(ValueError, match="invalid inline artifact"):
        ledger.read_inline(ARTIFACT)


def test_inline_size_limit_and_type_are_enforced_before_recording(tmp_path, monkeypatch):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    monkeypatch.setattr(ledger_module, "MAX_INLINE_ARTIFACT_BYTES", 2)
    with pytest.raises(ValueError, match="size limit"):
        ledger.record_inline(snapshot(), b"abc")
    with pytest.raises(TypeError, match="bytes"):
        ledger.record_inline(snapshot(), "abc")
    assert ledger.latest("foundry", PARTITION) == ()


def test_version_one_ledger_migrates_without_changing_external_snapshots(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    ledger.record(snapshot())
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE inline_artifacts")
        db.execute("DROP TABLE collection_attempts")
        db.execute("PRAGMA user_version = 1")
    migrated = SnapshotLedger(path)
    assert migrated.latest("foundry", PARTITION) == (snapshot(),)
    with pytest.raises(KeyError):
        migrated.read_inline(ARTIFACT)
    assert migrated.record_inline(snapshot(revision=2, artifact_id=CORRECTION), b"corrected")
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3


def test_concurrent_inline_replays_commit_once(tmp_path):
    path = tmp_path / "ledger.db"
    SnapshotLedger(path)
    barrier = Barrier(2)

    def worker():
        ledger = SnapshotLedger(path)
        barrier.wait(timeout=5)
        return ledger.record_inline(snapshot(), b"same")

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [False, True]
    assert SnapshotLedger(path).read_inline(ARTIFACT) == b"same"


def test_collection_health_keeps_last_success_on_denial_and_replay(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    assert ledger.collection_health("foundry", PARTITION).state == "unavailable"
    complete = CollectionAttempt(
        CORRECTION, "foundry", PARTITION, NOW, NOW + timedelta(hours=1), "complete", ARTIFACT
    )
    with pytest.raises(ValueError, match="matching recorded snapshot"):
        ledger.record_attempt(complete)
    ledger.record_inline(snapshot(), b"snapshot")
    assert ledger.record_attempt(complete)
    assert not ledger.record_attempt(complete)
    assert ledger.collection_health("foundry", PARTITION).state == "available"
    denied = CollectionAttempt(
        "00000000-0000-0000-0000-000000000004",
        "foundry",
        PARTITION,
        NOW + timedelta(hours=1),
        NOW + timedelta(hours=2),
        "denied",
    )
    assert ledger.record_attempt(denied)
    health = SnapshotLedger(path).collection_health("foundry", PARTITION)
    assert (health.state, health.latest_attempt, health.last_success) == ("stale", denied, complete)
    assert ledger.latest("foundry", PARTITION) == (snapshot(),)
    assert ledger.contiguous_end("foundry", PARTITION, NOW) == NOW + timedelta(hours=1)
    assert ledger.collection_health("m365", PARTITION).state == "unavailable"
    with pytest.raises(ValueError, match="conflicts"):
        ledger.record_attempt(replace(denied, status="failed"))
    assert ledger.collection_health("foundry", PARTITION) == health


def test_attempts_require_matching_scope_and_do_not_accept_partial_artifacts(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    ledger.record_inline(snapshot(), b"snapshot")
    attempt = CollectionAttempt(
        CORRECTION, "foundry", PARTITION, NOW, NOW + timedelta(hours=1), "complete", ARTIFACT
    )
    with pytest.raises(ValueError, match="matching recorded snapshot"):
        ledger.record_attempt(replace(attempt, source="github"))
    with pytest.raises(ValueError, match="matching recorded snapshot"):
        ledger.record_attempt(replace(attempt, end=NOW + timedelta(hours=2)))
    with pytest.raises(ValueError, match="noncomplete"):
        ledger.record_attempt(replace(attempt, status="incomplete"))
    with pytest.raises(ValueError, match="nil"):
        ledger.record_attempt(replace(attempt, attempt_id="00000000-0000-0000-0000-000000000000"))
    assert ledger.collection_health("foundry", PARTITION).state == "unavailable"


def test_version_two_ledger_migrates_with_existing_artifacts(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    ledger.record_inline(snapshot(), b"snapshot")
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE collection_attempts")
        db.execute("PRAGMA user_version = 2")
    migrated = SnapshotLedger(path)
    assert migrated.read_inline(ARTIFACT) == b"snapshot"
    assert migrated.latest("foundry", PARTITION) == (snapshot(),)
    assert migrated.collection_health("foundry", PARTITION).state == "unavailable"


def test_health_rejects_tampered_status_and_missing_snapshot(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    ledger.record_inline(snapshot(), b"snapshot")
    attempt = CollectionAttempt(
        CORRECTION, "foundry", PARTITION, NOW, NOW + timedelta(hours=1), "complete", ARTIFACT
    )
    ledger.record_attempt(attempt)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE collection_attempts SET status = 'unknown'")
    with pytest.raises(ValueError, match="invalid stored"):
        ledger.collection_health("foundry", PARTITION)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE collection_attempts SET status = 'complete'")
        db.execute("DELETE FROM snapshots")
    with pytest.raises(ValueError, match="no matching snapshot"):
        ledger.collection_health("foundry", PARTITION)


def test_concurrent_complete_outcome_replays_commit_once(tmp_path):
    path = tmp_path / "ledger.db"
    SnapshotLedger(path)
    barrier = Barrier(2)
    attempt = CollectionAttempt(
        CORRECTION, "foundry", PARTITION, NOW, NOW + timedelta(hours=1), "complete", ARTIFACT
    )

    def worker():
        ledger = SnapshotLedger(path)
        barrier.wait(timeout=5)
        return ledger.record_inline_with_attempt(snapshot(), b"snapshot", attempt)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [
            (False, False),
            (True, True),
        ]
    health = SnapshotLedger(path).collection_health("foundry", PARTITION)
    assert health.state == "available"
    assert health.latest_attempt == health.last_success == attempt
