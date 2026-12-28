import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from unified_ai_finops import ledger as ledger_module
from unified_ai_finops.ledger import SnapshotLedger
from unified_ai_finops.local_recovery import read_recovery_range
from unified_ai_finops.sources.foundry import COLUMNS
from unified_ai_finops.sources.foundry_checkpoint import record_foundry_scope
from unified_ai_finops.sources.foundry_scopes import FoundryScope, ScopeResult
from unified_ai_finops.sources.github_checkpoint import record_github_feed
from unified_ai_finops.sources.github_config import GitHubFeed, GitHubFeedResult
from unified_ai_finops.sources.m365_checkpoint import M365UserFeedResult, record_m365_user_credits

TENANT = "00000000-0000-0000-0000-000000000001"
WORKSPACE = "00000000-0000-0000-0000-000000000002"
ARTIFACTS = tuple(f"00000000-0000-0000-0000-{number:012d}" for number in range(3, 10))
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
START = datetime(2020, 7, 1, tzinfo=UTC)
DAY = timedelta(days=1)


def foundry(start=START, tokens=2):
    row = dict.fromkeys(COLUMNS)
    row.update(
        TimeGenerated=start.isoformat(),
        ResourceId=RESOURCE,
        Category="RequestResponse",
        PromptTokens=tokens,
    )
    return ScopeResult(
        FoundryScope(TENANT, WORKSPACE, (RESOURCE,)), start, start + DAY, "complete", (row,)
    )


def test_recovery_selects_latest_revision_and_exact_contiguous_range(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = record_foundry_scope(ledger, foundry(), artifact_id=ARTIFACTS[0], revision=1)
    record_foundry_scope(ledger, foundry(START + DAY), artifact_id=ARTIFACTS[1], revision=1)
    corrected, _ = record_foundry_scope(
        ledger, foundry(tokens=7), artifact_id=ARTIFACTS[2], revision=2
    )
    recovered = read_recovery_range(
        ledger, source="foundry", partition_id=first.partition_id, start=START, end=START + 2 * DAY
    )
    assert [item.snapshot.revision for item in recovered] == [2, 1]
    assert recovered[0].snapshot == corrected
    assert recovered[0].result.rows[0]["PromptTokens"] == 7
    assert recovered[1].result.rows[0]["PromptTokens"] == 2

    for lower, upper in (
        (START + timedelta(hours=1), START + DAY),
        (START, START + timedelta(hours=1)),
        (START, START + 3 * DAY),
    ):
        with pytest.raises(ValueError, match="exactly covered"):
            read_recovery_range(
                ledger, source="foundry", partition_id=first.partition_id, start=lower, end=upper
            )


def test_recovery_refuses_missing_or_corrupted_latest_artifact(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = record_foundry_scope(ledger, foundry(), artifact_id=ARTIFACTS[0], revision=1)
    correction = replace(first, revision=2, artifact_id=ARTIFACTS[1])
    assert ledger.record(correction)
    with pytest.raises(KeyError, match="inline artifact"):
        read_recovery_range(
            ledger, source="foundry", partition_id=first.partition_id, start=START, end=START + DAY
        )

    with sqlite3.connect(ledger.path) as db:
        db.execute(
            "INSERT INTO inline_artifacts VALUES (?, ?)",
            (correction.artifact_id, b"{}"),
        )
    with pytest.raises(ValueError):
        read_recovery_range(
            ledger, source="foundry", partition_id=first.partition_id, start=START, end=START + DAY
        )


def test_recovery_supports_github_and_m365_without_combining_them(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    day = date(2020, 7, 1)
    feed = GitHubFeed(
        scope_kind="enterprise",
        scope_name="example",
        report="ai_credit",
        effective_from=date(2020, 1, 1),
        effective_to=date(2021, 1, 1),
    )
    github, _ = record_github_feed(
        ledger, GitHubFeedResult(feed, day, "complete", ()), artifact_id=ARTIFACTS[0], revision=1
    )
    m365, _ = record_m365_user_credits(
        ledger,
        M365UserFeedResult(TENANT, day, "complete", ()),
        artifact_id=ARTIFACTS[1],
        revision=1,
    )
    for snapshot in (github, m365):
        recovered = read_recovery_range(
            ledger,
            source=snapshot.source,
            partition_id=snapshot.partition_id,
            start=START,
            end=START + DAY,
        )
        assert len(recovered) == 1
        assert recovered[0].snapshot == snapshot


def test_recovery_limits_windows_and_bytes_before_readback(tmp_path, monkeypatch):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = record_foundry_scope(ledger, foundry(), artifact_id=ARTIFACTS[0], revision=1)
    record_foundry_scope(ledger, foundry(START + DAY), artifact_id=ARTIFACTS[1], revision=1)
    monkeypatch.setattr(ledger_module, "MAX_RECOVERY_WINDOWS", 2)
    assert len(ledger.read_inline_range("foundry", first.partition_id, START, START + 2 * DAY)) == 2
    monkeypatch.setattr(ledger_module, "MAX_RECOVERY_WINDOWS", 1)
    with pytest.raises(ValueError, match="window limit"):
        ledger.read_inline_range("foundry", first.partition_id, START, START + 2 * DAY)
    monkeypatch.setattr(ledger_module, "MAX_RECOVERY_BYTES", 1)
    with pytest.raises(ValueError, match="byte limit"):
        ledger.read_inline_range("foundry", first.partition_id, START, START + DAY)


def test_recovery_rejects_interior_gap_and_never_creates_a_missing_database(tmp_path):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = record_foundry_scope(ledger, foundry(), artifact_id=ARTIFACTS[0], revision=1)
    record_foundry_scope(ledger, foundry(START + 2 * DAY), artifact_id=ARTIFACTS[1], revision=1)
    with pytest.raises(ValueError, match="exactly covered"):
        ledger.read_inline_range("foundry", first.partition_id, START, START + 3 * DAY)

    ledger.path = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        ledger.read_inline_range("foundry", first.partition_id, START, START + DAY)
    assert not ledger.path.exists()


def test_recovery_uses_one_sqlite_read_snapshot_during_concurrent_revision(tmp_path, monkeypatch):
    ledger = SnapshotLedger(tmp_path / "ledger.db")
    first, _ = record_foundry_scope(ledger, foundry(), artifact_id=ARTIFACTS[0], revision=1)
    with sqlite3.connect(ledger.path) as db:
        db.execute("PRAGMA journal_mode=WAL")

    connect = sqlite3.connect
    injected = False

    class Connection:
        def __init__(self, wrapped):
            self.wrapped = wrapped

        def __enter__(self):
            self.wrapped.__enter__()
            return self

        def __exit__(self, *args):
            return self.wrapped.__exit__(*args)

        def close(self):
            self.wrapped.close()

        def execute(self, query, parameters=()):
            nonlocal injected
            if query.startswith("SELECT typeof(payload)") and not injected:
                injected = True
                record_foundry_scope(
                    ledger, foundry(tokens=9), artifact_id=ARTIFACTS[1], revision=2
                )
            return self.wrapped.execute(query, parameters)

    def connect_once(*args, **kwargs):
        connection = connect(*args, **kwargs)
        return connection if injected else Connection(connection)

    monkeypatch.setattr(ledger_module.sqlite3, "connect", connect_once)
    recovered = read_recovery_range(
        ledger, source="foundry", partition_id=first.partition_id, start=START, end=START + DAY
    )
    assert injected
    assert recovered[0].snapshot.revision == 1
    assert recovered[0].result.rows[0]["PromptTokens"] == 2
    assert ledger.latest("foundry", first.partition_id)[0].revision == 2
