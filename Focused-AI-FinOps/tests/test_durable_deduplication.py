import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from threading import Barrier

import pytest

from unified_ai_finops import durable_deduplication as replay_module
from unified_ai_finops.durable_deduplication import DurableReplayStore
from unified_ai_finops.models import SourceScope, UsageObservation


def observation(*, source="foundry", native_id="attempt-1", input_tokens=10):
    return UsageObservation(
        scope=SourceScope(tenant_id="tenant-a", resource_id="resource-a", source=source),
        native_id=native_id,
        observed_at=datetime(2026, 12, 1, tzinfo=UTC),
        rule_id="synthetic",
        rule_version="1",
        input_tokens=input_tokens,
    )


def test_replay_survives_restart_and_later_conflict_withdraws_key(tmp_path):
    path = tmp_path / "replay.db"
    original = observation()
    other_source = observation(source="otel")
    store = DurableReplayStore(path)
    first = store.record([original, original, other_source])
    assert (first.generation, first.new_variants, first.repeated_variants) == (1, 2, 1)
    assert store.snapshot().observations == (original, other_source)

    store = DurableReplayStore(path)
    result = store.record([observation(input_tokens=11), original])
    snapshot = store.snapshot()
    assert (result.generation, result.new_variants, result.repeated_variants) == (2, 1, 1)
    assert snapshot.generation == 2
    assert snapshot.observations == (other_source,)
    assert snapshot.conflicts[0].observations == (original, observation(input_tokens=11))
    assert store.record([original]).generation == 2


def test_same_instant_with_different_timezone_is_a_replay(tmp_path):
    store = DurableReplayStore(tmp_path / "replay.db")
    original = observation()
    zone = timezone(timedelta(hours=3))
    equivalent = original.model_copy(update={"observed_at": original.observed_at.astimezone(zone)})
    result = store.record([original, equivalent])
    assert (result.new_variants, result.repeated_variants) == (1, 1)
    assert store.snapshot().observations == (original,)


def test_invalid_or_oversized_batch_does_not_change_state(tmp_path, monkeypatch):
    store = DurableReplayStore(tmp_path / "replay.db")
    invalid = observation().model_copy(update={"input_tokens": -1})
    with pytest.raises(ValueError):
        store.record([observation(), invalid])
    monkeypatch.setattr(replay_module, "MAX_BATCH", 1)
    with pytest.raises(ValueError, match="batch exceeds"):
        store.record([observation(), observation()])
    assert store.snapshot().observations == ()
    assert store.snapshot().generation == 0


def test_snapshot_limit_fails_instead_of_returning_partial_data(tmp_path, monkeypatch):
    store = DurableReplayStore(tmp_path / "replay.db")
    store.record([observation(), observation(native_id="attempt-2")])
    monkeypatch.setattr(replay_module, "MAX_SNAPSHOT_VARIANTS", 1)
    with pytest.raises(ValueError, match="snapshot exceeds"):
        store.snapshot()


def test_store_limit_and_generation_overflow_roll_back(tmp_path, monkeypatch):
    path = tmp_path / "replay.db"
    store = DurableReplayStore(path)
    store.record([observation()])
    monkeypatch.setattr(replay_module, "MAX_SNAPSHOT_VARIANTS", 1)
    with pytest.raises(ValueError, match="store exceeds"):
        store.record([observation(native_id="attempt-2")])
    assert store.snapshot().observations == (observation(),)

    monkeypatch.setattr(replay_module, "MAX_SNAPSHOT_VARIANTS", 2)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE state SET generation = 9223372036854775807")
    with pytest.raises(ValueError, match="generation"):
        store.record([observation(native_id="attempt-2")])
    assert store.snapshot().observations == (observation(),)


def test_concurrent_replays_are_transactional(tmp_path):
    path = tmp_path / "replay.db"
    DurableReplayStore(path)
    barrier = Barrier(2)

    def worker():
        store = DurableReplayStore(path)
        barrier.wait(timeout=5)
        return store.record([observation()])

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(worker) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert sorted(result.new_variants for result in results) == [0, 1]
    assert DurableReplayStore(path).snapshot().generation == 1


def test_unrelated_or_missing_schema_is_rejected(tmp_path):
    unrelated = tmp_path / "unrelated.db"
    with sqlite3.connect(unrelated) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER)")
    with pytest.raises(ValueError, match="empty database"):
        DurableReplayStore(unrelated)
    path = tmp_path / "replay.db"
    DurableReplayStore(path)
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE variants")
    with pytest.raises(ValueError, match="schema"):
        DurableReplayStore(path)


def test_payload_key_mismatch_fails_closed(tmp_path):
    path = tmp_path / "replay.db"
    store = DurableReplayStore(path)
    store.record([observation()])
    with sqlite3.connect(path) as db:
        db.execute("UPDATE variants SET tenant = 'different'")
    with pytest.raises(ValueError, match="key does not match"):
        store.snapshot()
