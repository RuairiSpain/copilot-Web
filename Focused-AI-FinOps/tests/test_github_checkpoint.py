import json
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from unified_ai_finops.curated import ReportingContext, allocate_github_feed
from unified_ai_finops.ledger import SnapshotLedger
from unified_ai_finops.mapping_import import parse_github_cost_center_proposals
from unified_ai_finops.sources.errors import SourceTransientError
from unified_ai_finops.sources.github import HttpResult, fetch_usage
from unified_ai_finops.sources.github_checkpoint import (
    read_github_feed,
    record_github_feed,
    record_github_outcome,
)
from unified_ai_finops.sources.github_config import GitHubFeed, collect_feeds

DAY = date(2026, 12, 1)
ARTIFACT = "00000000-0000-0000-0000-000000000001"
OTHER_ARTIFACT = "00000000-0000-0000-0000-000000000002"


def feed(scope_name="example"):
    return GitHubFeed(
        scope_kind="enterprise",
        scope_name=scope_name,
        report="ai_credit",
        effective_from=date(2026, 1, 1),
        effective_to=date(2027, 1, 1),
    )


def collect(day=DAY, scope_name="example", *, configured_feed=None):
    item = {
        "product": "Copilot",
        "sku": "demo",
        "model": "demo",
        "unitType": "credits",
        "pricePerUnit": 0.1,
        "grossQuantity": 3,
        "grossAmount": 0.3,
        "discountQuantity": 0,
        "discountAmount": 0,
        "netQuantity": 3,
        "netAmount": 0.3,
        "tokenInput": 11,
    }
    response = HttpResult(
        json.dumps(
            {
                "timePeriod": {"year": day.year, "month": day.month, "day": day.day},
                "enterprise": scope_name,
                "usageItems": [item],
            }
        ).encode(),
        None,
    )
    return collect_feeds(
        feeds=[configured_feed or feed(scope_name)],
        day=day,
        token_for_feed=lambda _: "synthetic-token",
        fetch=lambda **kwargs: fetch_usage(**kwargs, request=lambda *_: response),
    )[0]


def test_github_feed_is_persisted_with_exact_decimal_and_replayed(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = collect()
    snapshot, created = record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    assert created
    assert snapshot.start == datetime(2026, 12, 1, tzinfo=UTC)
    assert snapshot.end == snapshot.start + timedelta(days=1)
    restored = read_github_feed(SnapshotLedger(ledger.path), ARTIFACT)
    assert restored == result
    assert type(restored.rows[0]["netAmount"]) is Decimal
    assert restored.rows[0]["netAmount"] == Decimal("0.3")
    assert ledger.contiguous_end("github", snapshot.partition_id, snapshot.start) == snapshot.end
    assert not record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)[1]


@pytest.mark.parametrize("status", ["incomplete", "failed", "denied"])
def test_noncomplete_feed_cannot_be_recorded(tmp_path, status):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    with pytest.raises(ValueError, match="only complete"):
        record_github_feed(
            ledger, replace(collect(), status=status), artifact_id=ARTIFACT, revision=1
        )
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_transient_feed_failure_preserves_retry_after():
    def transient(**_kwargs):
        raise SourceTransientError("throttled", retry_after=100)

    result = collect_feeds(
        feeds=[feed()],
        day=DAY,
        token_for_feed=lambda _: "synthetic-token",
        fetch=transient,
    )[0]
    assert result.status == "failed"
    assert result.rows == ()
    assert result.retry_after == 100


def test_current_and_future_github_days_cannot_be_recorded(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    current = datetime.now(UTC).date()
    configured_feed = replace_feed_interval(current)
    previous = collect(current - timedelta(days=1), configured_feed=configured_feed)
    for day in (current, current + timedelta(days=1)):
        with pytest.raises(ValueError, match="feed interval"):
            record_github_feed(
                ledger,
                replace(previous, day=day),
                artifact_id=ARTIFACT,
                revision=1,
            )
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def replace_feed_interval(current):
    return feed().model_copy(
        update={
            "effective_from": current - timedelta(days=1),
            "effective_to": current + timedelta(days=2),
        }
    )


@pytest.mark.parametrize("status", ["incomplete", "failed", "denied"])
def test_current_github_attempt_updates_health_without_a_snapshot(tmp_path, status):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    current = datetime.now(UTC).date()
    configured_feed = replace_feed_interval(current)
    previous = collect(current - timedelta(days=1), configured_feed=configured_feed)
    complete, _ = record_github_outcome(
        ledger, previous, attempt_id="00000000-0000-0000-0000-000000000010", artifact_id=ARTIFACT
    )
    ongoing = replace(previous, day=current, status=status, rows=())
    attempt, created = record_github_outcome(
        ledger, ongoing, attempt_id="00000000-0000-0000-0000-000000000011"
    )
    health = ledger.collection_health("github", complete.partition_id)
    assert created and attempt.artifact_id is None
    assert (health.state, health.latest_attempt, health.last_success) == (
        "stale",
        attempt,
        complete,
    )
    with pytest.raises(ValueError, match="feed interval"):
        record_github_outcome(
            ledger,
            replace(ongoing, day=current + timedelta(days=2)),
            attempt_id="00000000-0000-0000-0000-000000000012",
        )


def test_unexpected_fields_or_inconsistent_token_status_fail_closed(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = collect()
    result.rows[0]["unapproved"] = "value"
    with pytest.raises(ValueError, match="unexpected"):
        record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    result = collect()
    result.rows[0]["tokenUsageStatus"] = "not_reported"
    with pytest.raises(ValueError, match="inconsistent"):
        record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    with pytest.raises(KeyError):
        ledger.read_inline(ARTIFACT)


def test_historical_incomplete_tokens_remain_missing_after_replay(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = collect(date(2026, 11, 30))
    record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    restored = read_github_feed(ledger, ARTIFACT)
    assert restored.rows[0]["tokenInput"] is None
    assert restored.rows[0]["tokenUsageStatus"] == "historically_incomplete"


def test_feed_scope_controls_partition_without_inventing_tenant(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = collect()
    first, _ = record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    changed = collect(scope_name="other")
    second, _ = record_github_feed(ledger, changed, artifact_id=OTHER_ARTIFACT, revision=1)
    assert first.partition_id != second.partition_id
    assert "tenant" not in json.loads(ledger.read_inline(ARTIFACT))["feed"]


def test_invalid_decimal_marker_in_stored_payload_is_rejected(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    record_github_feed(ledger, collect(), artifact_id=ARTIFACT, revision=1)
    payload = json.loads(ledger.read_inline(ARTIFACT))
    payload["rows"][0]["netAmount"] = {"decimal": "NaN"}
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE inline_artifacts SET payload = ? WHERE artifact_id = ?",
            (json.dumps(payload).encode(), ARTIFACT),
        )
    with pytest.raises(ValueError):
        read_github_feed(ledger, ARTIFACT)


def test_snapshot_metadata_must_match_feed_contents(tmp_path):
    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)
    record_github_feed(ledger, collect(), artifact_id=ARTIFACT, revision=1)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE snapshots SET row_count = 2 WHERE artifact_id = ?", (ARTIFACT,))
    with pytest.raises(ValueError, match="metadata does not match"):
        read_github_feed(ledger, ARTIFACT)


def test_filtered_enterprise_snapshot_allocates_only_to_approved_center(tmp_path):
    center_id = UUID("10000000-0000-0000-0000-000000000001")
    selected_feed = feed().model_copy(update={"cost_center_id": center_id})
    item = {
        "product": "Copilot",
        "sku": "demo",
        "model": "demo",
        "unitType": "credits",
        "pricePerUnit": 0.1,
        "grossQuantity": 3,
        "grossAmount": 0.3,
        "discountQuantity": 0,
        "discountAmount": 0,
        "netQuantity": 3,
        "netAmount": 0.3,
        "tokenInput": 11,
    }
    response = HttpResult(
        json.dumps(
            {
                "timePeriod": {"year": DAY.year, "month": DAY.month, "day": DAY.day},
                "enterprise": "example",
                "costCenter": {"id": str(center_id)},
                "usageItems": [item],
            }
        ).encode(),
        None,
    )
    result = collect_feeds(
        feeds=[selected_feed],
        day=DAY,
        token_for_feed=lambda _: "synthetic-token",
        fetch=lambda **kwargs: fetch_usage(**kwargs, request=lambda *_: response),
    )[0]
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    record_github_feed(ledger, result, artifact_id=ARTIFACT, revision=1)
    restored = read_github_feed(ledger, ARTIFACT)
    context = ReportingContext(
        tenant_key="tenant",
        resource_key="github-enterprise",
        owner_kind="unknown",
        owner_key=None,
        cost_center_key=None,
        allocation_status="unallocated",
        series_key="credits-by-center",
        grain="daily",
    )
    mapping = parse_github_cost_center_proposals(
        "enterprise,cost_center_id,reporting_center_key,effective_from,effective_to,"
        "priority,rule_id\n"
        f"example,{center_id},approved-center,2026-12-01,2026-12-02,1,approved-rule\n"
    )[0]
    options = {
        "result": restored,
        "context": context,
        "series_by_dimension": {("Copilot", "demo", "demo", "credits"): "credits-by-model"},
        "verified_currency": "USD",
    }
    assert allocate_github_feed(**options, assignments=[mapping]).allocation_status == "unallocated"
    allocated = allocate_github_feed(
        **options, assignments=[mapping.model_copy(update={"approved": True})]
    )
    assert allocated.allocation_status == "allocated"
    assert all(row.cost_center_key == "approved-center" for row in allocated.measures)
    amounts = {row.measure: row.quantity for row in allocated.measures}
    assert amounts["net_reported_amount"] == Decimal("0.3")
    assert amounts["input_tokens"] == Decimal(11)


def test_github_outcomes_persist_success_and_mark_later_failure_stale(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    result = collect()
    complete, created = record_github_outcome(
        ledger, result, attempt_id="00000000-0000-0000-0000-000000000010", artifact_id=ARTIFACT
    )
    assert created and read_github_feed(ledger, ARTIFACT) == result
    failure, created = record_github_outcome(
        ledger,
        replace(result, status="incomplete", rows=()),
        attempt_id="00000000-0000-0000-0000-000000000011",
    )
    assert created and failure.artifact_id is None
    health = SnapshotLedger(ledger.path).collection_health("github", complete.partition_id)
    assert (health.state, health.latest_attempt, health.last_success) == (
        "stale",
        failure,
        complete,
    )
    with pytest.raises(ValueError, match="cannot contain rows"):
        record_github_outcome(
            ledger,
            replace(result, status="failed"),
            attempt_id="00000000-0000-0000-0000-000000000012",
        )
    assert ledger.collection_health("github", complete.partition_id) == health
