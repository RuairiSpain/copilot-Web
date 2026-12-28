import json
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from unified_ai_finops.ledger import SnapshotLedger
from unified_ai_finops.normalization import normalize_m365_credit
from unified_ai_finops.sources.errors import SourceError
from unified_ai_finops.sources.m365 import GraphResult
from unified_ai_finops.sources.m365_checkpoint import (
    M365UserFeedResult,
    collect_and_record_m365_user_credits,
    read_m365_user_credits,
    record_m365_outcome,
    record_m365_user_credits,
)

TENANT = "00000000-0000-0000-0000-000000000001"
USER = "00000000-0000-0000-0000-000000000002"
ARTIFACT = "00000000-0000-0000-0000-000000000003"
OTHER_ARTIFACT = "00000000-0000-0000-0000-000000000004"
DAY = date(2020, 7, 1)


def collect(ledger, request, **changes):
    kwargs = {
        "tenant_id": TENANT,
        "day": DAY,
        "token": "synthetic-token",
        "artifact_id": ARTIFACT,
        "revision": 1,
        "enabled": True,
        "approved_person_level": True,
        "request": request,
    }
    return collect_and_record_m365_user_credits(ledger, **(kwargs | changes))


def response():
    return GraphResult(
        json.dumps(
            {
                "value": [
                    {
                        "userId": USER,
                        "unit": "copilotCredit",
                        "consumedQuantity": 3.25,
                        "sessionCount": 2,
                        "unapproved": "not stored",
                    }
                ]
            }
        ).encode()
    )


def test_collect_persist_restore_and_normalize_user_credits(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    snapshot, created = collect(ledger, lambda *_: response())
    assert created
    assert snapshot.start == datetime(2020, 7, 1, tzinfo=UTC)
    assert snapshot.end == snapshot.start + timedelta(days=1)
    restored = read_m365_user_credits(SnapshotLedger(ledger.path), ARTIFACT)
    assert restored.tenant_id == TENANT
    assert restored.rows[0]["consumedQuantity"] == Decimal("3.25")
    assert type(restored.rows[0]["consumedQuantity"]) is Decimal
    assert "unapproved" not in restored.rows[0]
    normalized = normalize_m365_credit(row=restored.rows[0], tenant_id=TENANT, reporting_day=DAY)
    assert normalized.quantity == Decimal("3.25")
    assert ledger.contiguous_end("m365", snapshot.partition_id, snapshot.start) == snapshot.end
    assert not collect(ledger, lambda *_: response())[1]


def test_disabled_and_partial_collection_never_create_artifact(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    with pytest.raises(PermissionError):
        collect(ledger, lambda *_: pytest.fail("disabled must not fetch"), enabled=False)

    def partial(url, _token):
        return GraphResult(
            json.dumps(
                {"value": [{"userId": USER, "unit": "copilotCredit"}], "@odata.nextLink": url}
            ).encode()
        )

    with pytest.raises(SourceError, match="loop"):
        collect(ledger, partial)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


@pytest.mark.parametrize("status", ["incomplete", "failed", "denied"])
def test_noncomplete_result_never_records(tmp_path, status):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = M365UserFeedResult(TENANT, DAY, status, ())
    with pytest.raises(ValueError, match="only complete"):
        record_m365_user_credits(ledger, result, artifact_id=ARTIFACT, revision=1)


def test_m365_outcomes_preserve_success_when_next_attempt_denied(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = M365UserFeedResult(
        TENANT,
        DAY,
        "complete",
        ({"userId": USER, "unit": "copilotCredit", "consumedQuantity": Decimal("3.25")},),
    )
    complete, created = record_m365_outcome(
        ledger, result, attempt_id="00000000-0000-0000-0000-000000000010", artifact_id=ARTIFACT
    )
    assert created and read_m365_user_credits(ledger, ARTIFACT) == result
    denied, created = record_m365_outcome(
        ledger,
        replace(result, status="denied", rows=()),
        attempt_id="00000000-0000-0000-0000-000000000011",
    )
    assert created and denied.artifact_id is None
    health = SnapshotLedger(ledger.path).collection_health("m365", complete.partition_id)
    assert (health.state, health.latest_attempt, health.last_success) == ("stale", denied, complete)
    with pytest.raises(ValueError, match="cannot contain rows"):
        record_m365_outcome(
            ledger,
            replace(result, status="failed"),
            attempt_id="00000000-0000-0000-0000-000000000012",
        )
    assert ledger.collection_health("m365", complete.partition_id) == health


def test_unexpected_fields_and_nonboolean_selections_fail_before_storage(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = M365UserFeedResult(
        TENANT, DAY, "complete", ({"userId": USER, "unit": "copilotCredit", "prompt": "x"},)
    )
    with pytest.raises(ValueError, match="unexpected"):
        record_m365_user_credits(ledger, result, artifact_id=ARTIFACT, revision=1)
    with pytest.raises(ValueError, match="boolean"):
        collect(ledger, lambda *_: pytest.fail("invalid flags must not fetch"), enabled=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


@pytest.mark.parametrize(
    "changes",
    [
        {"userId": "not-a-uuid"},
        {"userId": USER, "consumedQuantity": Decimal("-0.01")},
        {"sessionCount": -1},
        {"sessionCount": Decimal("1.5")},
    ],
)
def test_unnormalizable_user_credit_fails_before_checkpoint(tmp_path, changes):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    row = {"userId": USER, "unit": "copilotCredit"} | changes
    result = M365UserFeedResult(TENANT, DAY, "complete", (row,))
    with pytest.raises(ValueError):
        record_m365_user_credits(ledger, result, artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_tenants_use_separate_partitions(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = collect(ledger, lambda *_: response())
    other_tenant = "00000000-0000-0000-0000-000000000005"
    other, _ = collect(
        ledger, lambda *_: response(), tenant_id=other_tenant, artifact_id=OTHER_ARTIFACT
    )
    assert first.partition_id != other.partition_id
    assert read_m365_user_credits(ledger, OTHER_ARTIFACT).tenant_id == other_tenant


def test_changed_replay_is_rejected_without_overwriting(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    collect(ledger, lambda *_: response())
    stored = read_m365_user_credits(ledger, ARTIFACT)
    rows = (dict(stored.rows[0], consumedQuantity=Decimal(4)),)
    with pytest.raises(ValueError, match="payload"):
        record_m365_user_credits(
            ledger, replace(stored, rows=rows), artifact_id=ARTIFACT, revision=1
        )
    assert read_m365_user_credits(ledger, ARTIFACT) == stored


def test_snapshot_metadata_must_match_user_credit_contents(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    collect(ledger, lambda *_: response())
    with sqlite3.connect(path) as db:
        db.execute("UPDATE snapshots SET row_count = 2 WHERE artifact_id = ?", (ARTIFACT,))
    with pytest.raises(ValueError, match="metadata does not match"):
        read_m365_user_credits(ledger, ARTIFACT)
