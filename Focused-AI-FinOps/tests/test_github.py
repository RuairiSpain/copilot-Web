import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from unified_ai_finops.sources import github
from unified_ai_finops.sources.errors import (
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from unified_ai_finops.sources.github import HttpResult, fetch_usage

DAY = date(2026, 12, 1)
CENTER = "00000000-0000-0000-0000-000000000001"
BASE = "https://api.github.com/enterprises/example/settings/billing/ai_credit/usage"


def fetch(request, **overrides):
    options = {
        "scope_kind": "enterprise",
        "scope_name": "example",
        "report": "ai_credit",
        "day": DAY,
        "token": "synthetic-token",
        "request": request,
    }
    return fetch_usage(**(options | overrides))


def response(items, **extra):
    return json.dumps(
        {
            "timePeriod": {"year": 2026, "month": 12, "day": 1},
            "enterprise": "example",
            "usageItems": items,
            **extra,
        }
    ).encode()


def item(**values):
    base = {
        "product": "Copilot",
        "sku": "demo",
        "model": "model",
        "unitType": "credits",
        "pricePerUnit": 0.1,
        "grossQuantity": 1,
        "grossAmount": 0.1,
        "discountQuantity": 0,
        "discountAmount": 0,
        "netQuantity": 1,
        "netAmount": 0.1,
    }
    return base | values


def test_github_rejects_ongoing_utc_day_before_transport(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 12, 1, 23, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(github, "datetime", Clock)
    with pytest.raises(ValueError, match="completed UTC day"):
        fetch(lambda *_: pytest.fail("must not fetch an unfinished day"))
    Clock.current += timedelta(minutes=1)
    assert fetch(lambda *_: HttpResult(response([]), None)) == []


def test_complete_report_is_minimized_and_decimal_preserved():
    def request(url, token):
        assert token == "synthetic-token"
        if "page=2" in url:
            return HttpResult(response([item(netAmount=0.1)]), None)
        link = f'<{BASE}?year=2026&month=12&day=1&page=2>; rel="next"'
        return HttpResult(response([item(private="x")]), link)

    rows = fetch(request)
    assert len(rows) == 2
    assert "private" not in rows[0]
    assert rows[1]["netAmount"] == Decimal("0.1")
    assert rows[0]["tokenUsageStatus"] == "not_reported"


def test_transient_page_retry_does_not_duplicate_previous_results():
    calls = {}
    sleeps = []

    def request(url, _token):
        calls[url] = calls.get(url, 0) + 1
        if "page=2" in url:
            if calls[url] == 1:
                raise SourceTransientError("throttled", retry_after=4)
            return HttpResult(response([item(netQuantity=2)]), None)
        link = f'<{BASE}?year=2026&month=12&day=1&page=2>; rel="next"'
        return HttpResult(response([item()]), link)

    rows = fetch(request, sleep=sleeps.append, jitter=lambda _a, _b: 0.0)
    assert [row["netQuantity"] for row in rows] == [1, 2]
    assert sorted(calls.values()) == [1, 2]
    assert sleeps == [4]


def test_long_retry_after_defers_without_sleeping_or_returning_partial_data():
    calls = []

    def request(url, _token):
        calls.append(url)
        raise SourceTransientError("throttled", retry_after=31)

    with pytest.raises(SourceTransientError):
        fetch(request, sleep=lambda _: pytest.fail("must not sleep"))
    assert len(calls) == 1


def test_row_limit_rejects_complete_report_instead_of_truncating_it():
    with pytest.raises(SourceIncompleteError, match="row limit"):
        fetch(lambda *_: HttpResult(response([item(), item()]), None), max_rows=1)


@pytest.mark.parametrize(
    "next_url",
    [
        "https://evil.example/report?year=2026&month=12&day=1",
        BASE + "?year=2026&month=12&day=2&page=2",
        BASE + "?year=2026&month=12&day=1&user=other",
    ],
)
def test_unsafe_pagination_fails_without_returning_partial_rows(next_url):
    def request(url, token):
        return HttpResult(response([item()]), f'<{next_url}>; rel="next"')

    with pytest.raises(SourceError):
        fetch(request)


def test_bad_schema_and_page_limit_fail_closed():
    with pytest.raises(SourceError, match="usageItems"):
        fetch(lambda url, token: HttpResult(b"{}", None))
    with pytest.raises(SourceError, match="page limit"):
        fetch(
            lambda url, token: HttpResult(
                response([]), f'<{BASE}?year=2026&month=12&day=1&page=2>; rel="next"'
            ),
            max_pages=1,
        )


def test_untrusted_scope_and_report_rejected():
    with pytest.raises(ValueError):
        fetch(lambda url, token: None, scope_name="../other")
    with pytest.raises(ValueError):
        fetch(lambda url, token: None, report="other")


def test_nested_values_do_not_bypass_projection():
    with pytest.raises(SourceError, match="text field"):
        fetch(lambda *_: HttpResult(response([item(sku={"private": "x"})]), None))


@pytest.mark.parametrize("bad_item", [{}, item(tokenInput=-1), item(tokenInput=0.5)])
def test_invalid_usage_items_are_rejected(bad_item):
    with pytest.raises(SourceError):
        fetch(lambda *_: HttpResult(response([bad_item]), None))


def test_historical_tokens_are_not_treated_as_complete():
    old_day = date(2026, 11, 30)
    data = {
        "timePeriod": {"year": 2026, "month": 11, "day": 30},
        "enterprise": "example",
        "usageItems": [item(tokenInput=0, tokenOutput=100)],
    }
    rows = fetch(lambda *_: HttpResult(json.dumps(data).encode(), None), day=old_day)
    assert rows[0]["tokenInput"] is None
    assert rows[0]["tokenOutput"] is None
    assert rows[0]["tokenUsageStatus"] == "historically_incomplete"
    assert rows[0]["netAmount"] == Decimal("0.1")


def test_enterprise_cost_center_is_verified_and_retained():
    rows = fetch(
        lambda url, _: HttpResult(response([item()], costCenter={"id": CENTER, "name": "x"}), None),
        cost_center_id=CENTER,
    )
    assert rows[0]["sourceCostCenterId"] == CENTER
    assert "name" not in rows[0]
    with pytest.raises(SourceError, match="cost center"):
        fetch(lambda *_: HttpResult(response([item()]), None), cost_center_id=CENTER)
    with pytest.raises(ValueError, match="enterprise"):
        fetch(lambda *_: None, scope_kind="organization", cost_center_id=CENTER)


def test_cost_center_filter_cannot_change_during_pagination():
    next_url = BASE + "?year=2026&month=12&day=1&cost_center_id=other&page=2"
    with pytest.raises(SourceError, match="scope"):
        fetch(
            lambda *_: HttpResult(
                response([item()], costCenter={"id": CENTER}), f'<{next_url}>; rel="next"'
            ),
            cost_center_id=CENTER,
        )


def test_mismatched_response_scope_is_rejected():
    with pytest.raises(SourceError, match="requested scope"):
        fetch(lambda *_: HttpResult(response([], enterprise="other"), None))


@pytest.mark.parametrize(
    "period",
    [
        {"year": 2026},
        {"year": 2026, "month": 12, "day": 2},
        {"year": 2026, "month": 12, "day": True},
    ],
)
def test_unknown_or_wrong_period_is_not_treated_as_a_daily_report(period):
    with pytest.raises(SourceError, match="requested day"):
        fetch(
            lambda *_: HttpResult(
                json.dumps({"timePeriod": period, "usageItems": []}).encode(), None
            )
        )
