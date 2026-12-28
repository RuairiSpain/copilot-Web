import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from unified_ai_finops.ledger import SnapshotLedger
from unified_ai_finops.sources.foundry import COLUMNS, LogResult, fetch_diagnostics
from unified_ai_finops.sources.foundry_checkpoint import record_foundry_scope
from unified_ai_finops.sources.foundry_scopes import FoundryScope, collect_scopes
from unified_ai_finops.sources.github import HttpResult, fetch_usage
from unified_ai_finops.sources.github_checkpoint import read_github_feed, record_github_feed
from unified_ai_finops.sources.github_config import GitHubFeed, collect_feeds
from unified_ai_finops.sources.m365 import GraphResult
from unified_ai_finops.sources.m365_checkpoint import (
    collect_and_record_m365_user_credits,
    read_m365_user_credits,
)

TENANT = "00000000-0000-0000-0000-000000000001"
WORKSPACE = "00000000-0000-0000-0000-000000000002"
USER = "00000000-0000-0000-0000-000000000003"
ARTIFACTS = tuple(f"00000000-0000-0000-0000-{n:012d}" for n in (10, 11, 12))
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
DAY = date(2020, 7, 1)
START = datetime(2020, 7, 1, tzinfo=UTC)
END = START + timedelta(days=1)


def test_three_sources_persist_and_replay_independently(tmp_path):
    log_row = [START.isoformat(), RESOURCE, "RequestResponse", None, "model", "deploy", 10, 5]
    log_row += [None] * 4
    log_response = LogResult(
        json.dumps(
            {"tables": [{"columns": [{"name": c} for c in COLUMNS], "rows": [log_row]}]}
        ).encode()
    )
    foundry = collect_scopes(
        scopes=[FoundryScope(TENANT, WORKSPACE, (RESOURCE,))],
        start=START,
        end=END,
        token_for_tenant=lambda _: "synthetic-token",
        fetch=lambda **kwargs: fetch_diagnostics(**kwargs, request=lambda *_: log_response),
    )[0]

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
        "tokenInput": 99,
    }
    github_response = HttpResult(
        json.dumps(
            {
                "enterprise": "example",
                "timePeriod": {"year": DAY.year, "month": DAY.month, "day": DAY.day},
                "usageItems": [item],
            }
        ).encode(),
        None,
    )
    github = collect_feeds(
        feeds=[
            GitHubFeed(
                scope_kind="enterprise",
                scope_name="example",
                report="ai_credit",
                effective_from=DAY,
                effective_to=DAY + timedelta(days=1),
            )
        ],
        day=DAY,
        token_for_feed=lambda _: "synthetic-token",
        fetch=lambda **kwargs: fetch_usage(**kwargs, request=lambda *_: github_response),
    )[0]
    graph_response = GraphResult(
        json.dumps(
            {"value": [{"userId": USER, "unit": "copilotCredit", "consumedQuantity": 3.25}]}
        ).encode()
    )

    path = tmp_path / "ledger.db"
    ledger = SnapshotLedger(path)

    def persist():
        return (
            record_foundry_scope(ledger, foundry, artifact_id=ARTIFACTS[0], revision=1),
            record_github_feed(ledger, github, artifact_id=ARTIFACTS[1], revision=1),
            collect_and_record_m365_user_credits(
                ledger,
                tenant_id=TENANT,
                day=DAY,
                token="synthetic-token",
                artifact_id=ARTIFACTS[2],
                revision=1,
                enabled=True,
                approved_person_level=True,
                request=lambda *_: graph_response,
            ),
        )

    snapshots = persist()
    assert [created for _, created in snapshots] == [True, True, True]
    assert [created for _, created in persist()] == [False, False, False]

    reopened = SnapshotLedger(path)
    assert json.loads(reopened.read_inline(ARTIFACTS[0]))["rows"][0]["PromptTokens"] == 10
    github_row = read_github_feed(reopened, ARTIFACTS[1]).rows[0]
    assert github_row["netAmount"] == Decimal("0.3")
    assert github_row["tokenInput"] is None
    assert read_m365_user_credits(reopened, ARTIFACTS[2]).rows[0]["consumedQuantity"] == Decimal(
        "3.25"
    )
    for snapshot, _ in snapshots:
        assert reopened.latest(snapshot.source, snapshot.partition_id) == (snapshot,)
        assert reopened.contiguous_end(snapshot.source, snapshot.partition_id, START) == END
