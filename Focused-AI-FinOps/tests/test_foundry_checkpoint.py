import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from unified_ai_finops.ledger import SnapshotLedger
from unified_ai_finops.models import SourceScope
from unified_ai_finops.normalization import normalize_foundry_detailed, normalize_foundry_request
from unified_ai_finops.sources import _checkpoint, foundry_checkpoint
from unified_ai_finops.sources.errors import SourceError
from unified_ai_finops.sources.foundry import (
    COLUMNS,
    DETAILED_COLUMNS,
    LogResult,
    fetch_diagnostics,
)
from unified_ai_finops.sources.foundry_checkpoint import (
    read_foundry_scope,
    record_foundry_outcome,
    record_foundry_scope,
)
from unified_ai_finops.sources.foundry_scopes import FoundryScope, ScopeResult, collect_scopes

TENANT = "00000000-0000-0000-0000-000000000001"
WORKSPACE = "00000000-0000-0000-0000-000000000002"
ARTIFACT = "00000000-0000-0000-0000-000000000003"
OTHER_ARTIFACT = "00000000-0000-0000-0000-000000000004"
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def result(*, category="RequestResponse", status="complete"):
    columns = COLUMNS if category == "RequestResponse" else DETAILED_COLUMNS
    row = dict.fromkeys(columns)
    row.update(
        TimeGenerated=NOW.isoformat(),
        ResourceId=RESOURCE,
        Category=category,
        PromptTokens=2 if category == "RequestResponse" else [1, 2],
    )
    return ScopeResult(
        FoundryScope(TENANT, WORKSPACE, (RESOURCE,), category=category),
        NOW,
        NOW + timedelta(hours=1),
        status,
        (row,),
    )


def test_complete_result_is_atomically_stored_and_replayable(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    snapshot, created = record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)
    assert created
    assert snapshot.row_count == 1
    payload = json.loads(ledger.read_inline(ARTIFACT))
    assert payload["schema"] == "foundry-diagnostics-snapshot/v1"
    assert payload["scope"]["tenant_id"] == TENANT
    assert payload["rows"][0]["PromptTokens"] == 2
    assert read_foundry_scope(ledger, ARTIFACT).rows[0]["PromptTokens"] == 2
    assert ledger.contiguous_end("foundry", snapshot.partition_id, NOW) == NOW + timedelta(hours=1)
    assert not record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)[1]
    changed = result()
    changed.rows[0]["PromptTokens"] = 3
    with pytest.raises(ValueError, match="payload"):
        record_foundry_scope(ledger, changed, artifact_id=ARTIFACT, revision=1)


def test_synthetic_collection_to_persisted_normalization(tmp_path):
    row = list(result().rows[0].values())
    response = LogResult(
        json.dumps(
            {"tables": [{"columns": [{"name": c} for c in COLUMNS], "rows": [row]}]}
        ).encode()
    )
    results = collect_scopes(
        scopes=[FoundryScope(TENANT, WORKSPACE, (RESOURCE,))],
        start=NOW,
        end=NOW + timedelta(hours=1),
        token_for_tenant=lambda _: "synthetic-token",
        fetch=lambda **kwargs: fetch_diagnostics(**kwargs, request=lambda *_: response),
    )
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    snapshot, _ = record_foundry_scope(ledger, results[0], artifact_id=ARTIFACT, revision=1)
    persisted = json.loads(ledger.read_inline(snapshot.artifact_id))
    observation = normalize_foundry_request(
        row=persisted["rows"][0],
        scope=SourceScope(tenant_id=TENANT, resource_id=RESOURCE, source="foundry"),
        native_id="externally-verified-synthetic-attempt",
    )
    assert observation.input_tokens == 2
    assert observation.output_tokens is None


@pytest.mark.parametrize("status", ["incomplete", "denied", "failed"])
def test_incomplete_or_failed_result_never_advances_checkpoint(tmp_path, status):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    with pytest.raises(ValueError, match="only complete"):
        record_foundry_scope(ledger, result(status=status), artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_category_is_in_partition_and_arrays_remain_raw(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    normal, _ = record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)
    detail, _ = record_foundry_scope(
        ledger,
        result(category="AzureOpenAIRequestUsage"),
        artifact_id=OTHER_ARTIFACT,
        revision=1,
    )
    assert normal.partition_id != detail.partition_id
    assert json.loads(ledger.read_inline(OTHER_ARTIFACT))["rows"][0]["PromptTokens"] == [1, 2]


def test_persisted_singleton_detailed_usage_can_be_normalized(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    detail = result(category="AzureOpenAIRequestUsage")
    detail.rows[0]["PromptTokens"] = [3]
    snapshot, _ = record_foundry_scope(ledger, detail, artifact_id=ARTIFACT, revision=1)
    persisted = read_foundry_scope(ledger, snapshot.artifact_id)
    observation = normalize_foundry_detailed(
        row=persisted.rows[0],
        scope=SourceScope(tenant_id=TENANT, resource_id=RESOURCE, source="foundry"),
        native_id="externally-verified-synthetic-attempt",
    )
    assert observation.input_tokens == 3
    assert observation.output_tokens is None


def test_snapshot_metadata_must_match_foundry_contents(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE snapshots SET row_count = 2 WHERE artifact_id = ?", (ARTIFACT,))
    with pytest.raises(ValueError, match="metadata does not match"):
        read_foundry_scope(ledger, ARTIFACT)


def test_scope_and_window_are_revalidated_before_storage(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    original = result()
    original.rows[0]["ResourceId"] = RESOURCE + "-other"
    with pytest.raises(SourceError, match="unauthorized resource"):
        record_foundry_scope(ledger, original, artifact_id=ARTIFACT, revision=1)
    original = result()
    original.rows[0]["TimeGenerated"] = (NOW + timedelta(hours=1)).isoformat()
    with pytest.raises(SourceError, match="outside"):
        record_foundry_scope(ledger, original, artifact_id=ARTIFACT, revision=1)
    original = result()
    original.rows[0]["prompt"] = "not allowed"
    with pytest.raises(ValueError, match="schema"):
        record_foundry_scope(ledger, original, artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_future_foundry_window_cannot_be_recorded_as_complete(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    start = datetime.now(UTC) + timedelta(days=2)
    original = result()
    future = replace(
        original,
        start=start,
        end=start + timedelta(hours=1),
        rows=(dict(original.rows[0], TimeGenerated=start.isoformat()),),
    )
    with pytest.raises(ValueError, match="window"):
        record_foundry_scope(ledger, future, artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


@pytest.mark.parametrize("status", ["incomplete", "failed", "denied"])
def test_ongoing_foundry_attempt_updates_health_without_a_snapshot(tmp_path, status):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    original = result()
    complete, _ = record_foundry_outcome(
        ledger, original, attempt_id="00000000-0000-0000-0000-000000000010", artifact_id=ARTIFACT
    )
    start = datetime.now(UTC)
    ongoing = replace(original, start=start, end=start + timedelta(hours=1), status=status, rows=())
    attempt, created = record_foundry_outcome(
        ledger, ongoing, attempt_id="00000000-0000-0000-0000-000000000011"
    )
    health = ledger.collection_health("foundry", complete.partition_id)
    assert created and attempt.artifact_id is None
    assert (health.state, health.latest_attempt, health.last_success) == (
        "stale",
        attempt,
        complete,
    )
    with pytest.raises(ValueError, match="window"):
        record_foundry_outcome(
            ledger, replace(ongoing, end=start), attempt_id="00000000-0000-0000-0000-000000000012"
        )


def test_stable_partition_normalizes_scope_but_not_tenants(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    original = result()
    first, _ = record_foundry_scope(ledger, original, artifact_id=ARTIFACT, revision=1)
    normalized_scope = replace(original.scope, resource_ids=(RESOURCE.upper(),))
    replay = replace(original, scope=normalized_scope)
    second, created = record_foundry_scope(ledger, replay, artifact_id=ARTIFACT, revision=1)
    assert second.partition_id == first.partition_id
    assert not created
    another_tenant = replace(original.scope, tenant_id="00000000-0000-0000-0000-000000000005")
    third, _ = record_foundry_scope(
        ledger, replace(original, scope=another_tenant), artifact_id=OTHER_ARTIFACT, revision=1
    )
    assert third.partition_id != first.partition_id


def test_row_and_payload_limits_fail_before_recording(tmp_path, monkeypatch):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    monkeypatch.setattr(foundry_checkpoint, "MAX_ROWS", 0)
    with pytest.raises(ValueError, match="row limit"):
        record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)
    monkeypatch.setattr(foundry_checkpoint, "MAX_ROWS", 1)
    monkeypatch.setattr(_checkpoint, "MAX_INLINE_ARTIFACT_BYTES", 10)
    with pytest.raises(ValueError, match="size limit"):
        record_foundry_scope(ledger, result(), artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_record_outcomes_preserves_last_success_after_denial(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    attempt_id = "00000000-0000-0000-0000-000000000010"
    denied_id = "00000000-0000-0000-0000-000000000011"
    complete, created = record_foundry_outcome(
        ledger, result(), attempt_id=attempt_id, artifact_id=ARTIFACT
    )
    assert created
    assert not record_foundry_outcome(
        ledger, result(), attempt_id=attempt_id, artifact_id=ARTIFACT
    )[1]
    original = result()
    denied_result = replace(
        original,
        start=original.end,
        end=original.end + timedelta(hours=1),
        status="denied",
        rows=(),
    )
    denied, created = record_foundry_outcome(ledger, denied_result, attempt_id=denied_id)
    assert created and denied.artifact_id is None
    health = SnapshotLedger(ledger.path).collection_health("foundry", complete.partition_id)
    assert (health.state, health.latest_attempt, health.last_success) == ("stale", denied, complete)
    assert ledger.contiguous_end("foundry", complete.partition_id, NOW) == original.end
    assert read_foundry_scope(ledger, ARTIFACT).rows == original.rows


def test_attempt_insert_failure_rolls_back_foundry_snapshot(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    with sqlite3.connect(path) as db:
        db.execute("""
            CREATE TRIGGER reject_outcome BEFORE INSERT ON collection_attempts
            BEGIN SELECT RAISE(ABORT, 'simulated outcome failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="simulated outcome failure"):
        record_foundry_outcome(
            ledger,
            result(),
            attempt_id="00000000-0000-0000-0000-000000000010",
            artifact_id=ARTIFACT,
        )
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)
    with pytest.raises(KeyError):
        ledger.get(ARTIFACT)


def test_conflicting_attempt_id_cannot_commit_a_new_snapshot(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    original = result()
    denied = replace(original, status="denied", rows=())
    attempt_id = "00000000-0000-0000-0000-000000000010"
    record_foundry_outcome(ledger, denied, attempt_id=attempt_id)
    with pytest.raises(ValueError, match="attempt ID conflicts"):
        record_foundry_outcome(ledger, original, attempt_id=attempt_id, artifact_id=ARTIFACT)
    with pytest.raises(KeyError):
        ledger.get(ARTIFACT)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_denied_tenant_does_not_change_other_tenant_health(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    original = result()
    complete, _ = record_foundry_outcome(
        ledger,
        original,
        attempt_id="00000000-0000-0000-0000-000000000010",
        artifact_id=ARTIFACT,
    )
    other_scope = replace(original.scope, tenant_id="00000000-0000-0000-0000-000000000099")
    denied, _ = record_foundry_outcome(
        ledger,
        replace(original, scope=other_scope, status="denied", rows=()),
        attempt_id="00000000-0000-0000-0000-000000000011",
    )
    assert complete.partition_id != denied.partition_id
    assert ledger.collection_health("foundry", complete.partition_id).state == "available"
    denied_health = ledger.collection_health("foundry", denied.partition_id)
    assert denied_health.state == "unavailable"
    assert denied_health.last_success is None
