import json
from datetime import date
from decimal import Decimal

import pytest

from unified_ai_finops.sources.errors import (
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from unified_ai_finops.sources.m365 import GraphResult, fetch_user_credits


def fetch(request, **overrides):
    options = {
        "enabled": True,
        "approved_person_level": True,
        "day": date(2026, 7, 1),
        "token": "synthetic-token",
        "request": request,
    }
    return fetch_user_credits(**(options | overrides))


def test_beta_and_person_level_access_require_independent_approval():
    with pytest.raises(PermissionError):
        fetch(lambda *_: None, enabled=False)
    with pytest.raises(PermissionError):
        fetch(lambda *_: None, approved_person_level=False)


@pytest.mark.parametrize(
    "flags",
    [
        {"enabled": "true"},
        {"enabled": True, "approved_person_level": "true"},
        {"enabled": 1, "approved_person_level": True},
    ],
)
def test_nonboolean_or_truthy_string_flags_never_send_graph(flags):
    with pytest.raises(ValueError, match="booleans"):
        fetch_user_credits(
            day=date(2026, 7, 1),
            token="synthetic-token",
            request=lambda *_: pytest.fail("invalid approval flags must not send"),
            **({"enabled": True, "approved_person_level": True} | flags),
        )


def test_credit_report_is_minimized():
    def request(url, token):
        assert "startDate=2026-07-01" in url
        return GraphResult(
            b'{"value":[{"userId":"synthetic","unit":"copilotCredit",'
            b'"consumedQuantity":1.5,"unapproved":"private"}]}'
        )

    assert fetch(request) == [
        {"userId": "synthetic", "unit": "copilotCredit", "consumedQuantity": Decimal("1.5")}
    ]


def test_page_retry_keeps_prior_pages_once_and_respects_retry_after():
    next_url = (
        "https://graph.microsoft.com/beta/copilot/costManagement/usageReports/userUsageRecords"
        "?startDate=2026-07-01&endDate=2026-07-02&$skiptoken=two"
    )
    calls = {}
    sleeps = []

    def request(url, _token):
        calls[url] = calls.get(url, 0) + 1
        if "$skiptoken" in url:
            if calls[url] == 1:
                raise SourceTransientError("throttled", retry_after=3)
            return GraphResult(b'{"value":[{"userId":"two","unit":"copilotCredit"}]}')
        return GraphResult(
            json.dumps(
                {
                    "value": [{"userId": "one", "unit": "copilotCredit"}],
                    "@odata.nextLink": next_url,
                }
            ).encode()
        )

    rows = fetch(request, sleep=sleeps.append, jitter=lambda _a, _b: 0.0)
    assert [row["userId"] for row in rows] == ["one", "two"]
    assert sorted(calls.values()) == [1, 2]
    assert sleeps == [3]


def test_exhausted_retry_never_returns_partial_graph_result():
    calls = []
    next_url = (
        "https://graph.microsoft.com/beta/copilot/costManagement/usageReports/userUsageRecords"
        "?startDate=2026-07-01&endDate=2026-07-02&$skiptoken=two"
    )

    def request(url, _token):
        calls.append(url)
        if "$skiptoken" in url:
            raise SourceTransientError("unavailable")
        return GraphResult(
            json.dumps(
                {
                    "value": [{"userId": "one", "unit": "copilotCredit"}],
                    "@odata.nextLink": next_url,
                }
            ).encode()
        )

    with pytest.raises(SourceTransientError):
        fetch(request, max_attempts=2, sleep=lambda _: None, jitter=lambda _a, _b: 0.0)
    assert len(calls) == 3


def test_row_limit_rejects_graph_result_without_truncating_it():
    body = b'{"value":[{"userId":"one","unit":"copilotCredit"},{"userId":"two","unit":"copilotCredit"}]}'
    with pytest.raises(SourceIncompleteError, match="row limit"):
        fetch(lambda *_: GraphResult(body), max_rows=1)


def test_untrusted_next_page_and_unknown_units_fail():
    with pytest.raises(SourceError, match="unsafe"):
        fetch(
            lambda *_: GraphResult(
                json.dumps({"value": [], "@odata.nextLink": "https://evil.example/"}).encode()
            )
        )
    with pytest.raises(SourceError, match="unsupported usage unit"):
        fetch(lambda *_: GraphResult(b'{"value":[{"unit":"tokens"}]}'))


def test_nested_identifier_rejected():
    with pytest.raises(SourceError, match="user identifier"):
        fetch(
            lambda *_: GraphResult(b'{"value":[{"unit":"copilotCredit","userId":{"secret":"x"}}]}')
        )
