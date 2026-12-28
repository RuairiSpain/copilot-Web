import json
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest

from unified_ai_finops.sources import foundry
from unified_ai_finops.sources.errors import (
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from unified_ai_finops.sources.foundry import (
    COLUMNS,
    DETAILED_COLUMNS,
    LogResult,
    _retry_after_seconds,
    fetch_diagnostics,
    fetch_partitioned_diagnostics,
)

WORKSPACE = "00000000-0000-0000-0000-000000000001"
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def fetch(request, **changes):
    options = {
        "workspace_id": WORKSPACE,
        "resource_ids": [RESOURCE],
        "start": NOW,
        "end": NOW + timedelta(hours=1),
        "token": "synthetic-token",
        "request": request,
    }
    return fetch_diagnostics(**(options | changes))


def response(rows, **extra):
    return LogResult(
        json.dumps(
            {"tables": [{"columns": [{"name": col} for col in COLUMNS], "rows": rows}], **extra}
        ).encode()
    )


def test_query_projects_only_allowlisted_fields():
    def request(workspace, token, body):
        data = json.loads(body)
        assert "properties_s" in data["query"]
        assert "AzureOpenAIRequestUsage" not in data["query"]
        assert "callerObjectId" not in data["query"]
        assert "CorrelationId = tostring(CorrelationId)" in data["query"]
        assert "TimeGenerated >= datetime(" in data["query"]
        assert "TimeGenerated < datetime(" in data["query"]
        assert "prompt" not in data["query"].lower().replace("prompttokens", "")
        row = ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9
        return response([row])

    assert fetch(request)[0]["ResourceId"] == RESOURCE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("00000000-0000-0000-0000-0000000000AA", "00000000-0000-0000-0000-0000000000aa"),
        ("", None),
        (None, None),
    ],
)
def test_caller_object_id_is_opt_in_and_remains_unclassified(raw, expected):
    def request(_workspace, _token, body):
        assert "CallerObjectId = tostring(p.callerObjectId)" in json.loads(body)["query"]
        row = ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9 + [raw]
        return LogResult(
            json.dumps(
                {
                    "tables": [
                        {
                            "columns": [{"name": col} for col in (*COLUMNS, "CallerObjectId")],
                            "rows": [row],
                        }
                    ]
                }
            ).encode()
        )

    assert fetch(request, include_caller_object_id=True)[0]["CallerObjectId"] == expected


def test_invalid_opted_in_caller_identifier_is_rejected():
    def request(*_args):
        row = ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9 + ["user@x"]
        return LogResult(
            json.dumps(
                {
                    "tables": [
                        {
                            "columns": [{"name": col} for col in (*COLUMNS, "CallerObjectId")],
                            "rows": [row],
                        }
                    ]
                }
            ).encode()
        )

    with pytest.raises(SourceError, match="caller object ID"):
        fetch(request, include_caller_object_id=True)


def test_partial_results_and_other_resources_fail_closed():
    with pytest.raises(SourceError, match="partial"):
        fetch(lambda *_: response([], error={"code": "PartialError"}))
    with pytest.raises(SourceError, match="unauthorized resource"):
        fetch(
            lambda *_: response(
                [["2026-12-01T00:00:00Z", RESOURCE + "-other", "RequestResponse"] + [None] * 9]
            )
        )


def test_default_request_response_query_rejects_detailed_usage_rows():
    with pytest.raises(SourceError, match="category"):
        fetch(
            lambda *_: response(
                [["2026-12-01T00:00:00Z", RESOURCE, "AzureOpenAIRequestUsage"] + [None] * 9]
            )
        )


def detailed_response(values):
    row = [
        "2026-12-01T00:00:00Z",
        RESOURCE,
        "AzureOpenAIRequestUsage",
        None,
        "model",
        "deployment",
        *values,
    ]
    return LogResult(
        json.dumps(
            {"tables": [{"columns": [{"name": c} for c in DETAILED_COLUMNS], "rows": [row]}]}
        ).encode()
    )


def test_detailed_usage_preserves_token_arrays_without_interpreting_them():
    values = [[1, 2], [0], None, None, [3], None, None, None, None, None]

    def request(_workspace, _token, body):
        query = json.loads(body)["query"]
        assert 'Category == "AzureOpenAIRequestUsage"' in query
        assert "LongContextCacheWriteTokens12h = p.longContextCacheWriteTokens12h" in query
        return detailed_response(values)

    row = fetch(request, category="AzureOpenAIRequestUsage")[0]
    assert row["PromptTokens"] == [1, 2]
    assert row["CachedTokens"] == [0]
    assert row["LongContextPromptTokens"] is None


@pytest.mark.parametrize("value", [1, [-1], [True], ["1"], {"value": 1}])
def test_detailed_usage_rejects_non_arrays_and_invalid_tokens(value):
    values = [value] + [None] * 9
    with pytest.raises(SourceError, match="invalid token"):
        fetch(lambda *_: detailed_response(values), category="AzureOpenAIRequestUsage")


def test_detailed_usage_partitioning_keeps_category_and_rejects_caller_opt_in():
    def request(_workspace, _token, body):
        assert 'Category == "AzureOpenAIRequestUsage"' in json.loads(body)["query"]
        return detailed_response([[0]] + [None] * 9)

    rows = partitioned(request, category="AzureOpenAIRequestUsage")
    assert rows[0]["PromptTokens"] == [0]
    with pytest.raises(ValueError, match="only for RequestResponse"):
        fetch(request, category="AzureOpenAIRequestUsage", include_caller_object_id=True)


def test_untrusted_scope_rejected_before_request():
    with pytest.raises(ValueError, match="resource ID"):
        fetch(lambda *_: None, resource_ids=[RESOURCE + '") | take 1 //'])


def test_unexpected_nested_data_and_outside_window_are_rejected():
    with pytest.raises(SourceError, match="invalid token"):
        fetch(
            lambda *_: response(
                [
                    ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"]
                    + [None] * 3
                    + [{"secret": "x"}]
                    + [None] * 5
                ]
            )
        )
    with pytest.raises(SourceError, match="invalid token"):
        fetch(
            lambda *_: response(
                [
                    ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"]
                    + [None] * 3
                    + [[1, 2]]
                    + [None] * 5
                ]
            )
        )
    with pytest.raises(SourceError, match="outside"):
        fetch(
            lambda *_: response(
                [["2026-12-01T01:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9]
            )
        )


def partitioned(request, **changes):
    options = {
        "workspace_id": WORKSPACE,
        "resource_ids": [RESOURCE],
        "start": NOW,
        "end": NOW + timedelta(hours=1),
        "token": "synthetic-token",
        "request": request,
        "sleep": lambda _: None,
        "jitter": lambda _low, high: high,
    }
    return fetch_partitioned_diagnostics(**(options | changes))


@pytest.mark.parametrize("collector", [fetch, partitioned])
def test_direct_foundry_collectors_reject_future_window_before_transport(collector):
    current = datetime.now(UTC)
    with pytest.raises(ValueError, match="complete before collection"):
        collector(
            lambda *_: pytest.fail("must not request an unfinished window"),
            start=current - timedelta(hours=1),
            end=current + timedelta(hours=1),
        )


def test_partial_window_splits_and_preserves_exclusive_boundaries():
    requested = []

    def request(_workspace, _token, body):
        data = json.loads(body)
        start, end = data["timespan"].split("/")
        requested.append((start, end))
        if len(requested) == 1:
            return response([], error={"code": "PartialError"})
        return response([[start, RESOURCE, "RequestResponse"] + [None] * 9])

    rows = partitioned(request)
    assert len(rows) == 2
    assert requested[1][1] == requested[2][0]
    assert [row["TimeGenerated"] for row in rows] == [requested[1][0], requested[2][0]]


def test_partitioned_collection_forwards_caller_opt_in():
    def request(_workspace, _token, body):
        assert "CallerObjectId = tostring(p.callerObjectId)" in json.loads(body)["query"]
        row = ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9 + [""]
        return LogResult(
            json.dumps(
                {
                    "tables": [
                        {
                            "columns": [{"name": col} for col in (*COLUMNS, "CallerObjectId")],
                            "rows": [row],
                        }
                    ]
                }
            ).encode()
        )

    assert partitioned(request, include_caller_object_id=True)[0]["CallerObjectId"] is None


def test_dst_fold_uses_instant_order_not_local_wall_clock():
    zone = ZoneInfo("America/New_York")
    first = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
    second = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
    requested = []

    def request(_workspace, _token, body):
        requested.append(json.loads(body)["timespan"])
        return response([])

    assert partitioned(request, start=first, end=second) == []
    assert requested == ["2026-11-01T05:30:00+00:00/2026-11-01T06:15:00+00:00"]
    with pytest.raises(ValueError, match="nonempty"):
        partitioned(request, start=second, end=first)
    assert len(requested) == 1


def test_transient_failures_are_bounded_and_other_failures_do_not_retry():
    attempts = []
    waits = []

    def transient(_workspace, _token, _body):
        attempts.append(1)
        if len(attempts) < 3:
            raise SourceTransientError("throttled")
        return response([])

    assert partitioned(transient, sleep=waits.append) == []
    assert len(attempts) == 3
    assert waits == [1, 2]

    def denied(_workspace, _token, _body):
        attempts.append(1)
        raise SourceError("denied")

    with pytest.raises(SourceError, match="denied"):
        partitioned(denied)
    assert len(attempts) == 4


def test_retry_after_is_respected_or_deferred_if_above_wait_limit():
    waits = []
    attempts = []

    def throttled(_workspace, _token, _body):
        attempts.append(1)
        if len(attempts) == 1:
            raise SourceTransientError("throttled", retry_after=5)
        return response([])

    assert partitioned(throttled, sleep=waits.append) == []
    assert waits == [5]

    def defer(_workspace, _token, _body):
        raise SourceTransientError("throttled", retry_after=31)

    with pytest.raises(SourceTransientError, match="throttled"):
        partitioned(defer, sleep=waits.append)
    assert waits == [5]


def test_retry_after_header_rejects_malformed_values():
    assert _retry_after_seconds("0005") == 5
    assert _retry_after_seconds("999999999") > 30
    with pytest.raises(SourceError, match="Retry-After"):
        _retry_after_seconds("invalid")


def test_truncated_http_read_is_retried(monkeypatch):
    attempts = []

    class Opener:
        def open(self, request, timeout):
            attempts.append(1)
            if len(attempts) == 1:
                raise IncompleteRead(b"partial")
            data = BytesIO(response([]).data)
            data.headers = {}
            return data

    monkeypatch.setattr(foundry, "build_opener", lambda *_: Opener())
    assert partitioned(foundry._request) == []
    assert len(attempts) == 2


def test_short_fixed_length_response_is_retried(monkeypatch):
    attempts = []

    class Opener:
        def open(self, request, timeout):
            attempts.append(1)
            content = response([]).data
            data = BytesIO(content[:-1] if len(attempts) == 1 else content)
            data.headers = {"Content-Length": str(len(content))}
            return data

    monkeypatch.setattr(foundry, "build_opener", lambda *_: Opener())
    assert partitioned(foundry._request) == []
    assert len(attempts) == 2


def test_incomplete_or_excess_results_never_return_a_partial_batch():
    def partial(*_args):
        return response([], error={"code": "PartialError"})

    with pytest.raises(SourceIncompleteError, match="minimum size"):
        partitioned(partial, min_window=timedelta(minutes=30))
    with pytest.raises(SourceIncompleteError, match="window limit"):
        partitioned(partial, max_windows=1)

    def two_rows(*_args):
        row = ["2026-12-01T00:00:00Z", RESOURCE, "RequestResponse"] + [None] * 9
        return response([row, row])

    with pytest.raises(SourceIncompleteError, match="row limit"):
        partitioned(two_rows, max_rows=1)
