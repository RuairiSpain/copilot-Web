import json
from decimal import Decimal
from urllib.parse import urlencode

import pytest

from unified_ai_finops.sources.errors import (
    SourceError,
    SourceIncompleteError,
    SourceTransientError,
)
from unified_ai_finops.sources.retail import fetch_retail_prices


def item(**overrides):
    return {
        "currencyCode": "USD",
        "armRegionName": "westeurope",
        "serviceName": "Azure OpenAI",
        "skuName": "synthetic",
        "retailPrice": 1.25,
    } | overrides


def fetch(request, **changes):
    args = {"region": "westeurope", "service_name": "Azure OpenAI", "request": request}
    return fetch_retail_prices(**(args | changes))


def test_fetch_retail_prices_preserves_decimal_and_minimizes():
    rows = fetch(lambda _: json.dumps({"Items": [item(private="discard")]}).encode())
    assert rows[0]["retailPrice"] == Decimal("1.25")
    assert "private" not in rows[0]


def test_next_link_is_scoped_and_incomplete_pages_fail():
    filters = {
        "$filter": "armRegionName eq 'westeurope' and serviceName eq 'Azure OpenAI'",
        "currencyCode": "'USD'",
        "$skip": "1000",
    }
    next_link = "https://prices.azure.com:443/api/retail/prices?" + urlencode(filters)

    def request(url):
        return json.dumps({"Items": [item()], "NextPageLink": next_link}).encode()

    with pytest.raises(SourceError, match="page limit"):
        fetch(request, max_pages=1)
    with pytest.raises(SourceError, match="outside"):
        fetch(lambda _: json.dumps({"Items": [item(currencyCode="EUR")]}).encode())
    with pytest.raises(ValueError):
        fetch(request, region="westeurope' or true")


def test_retail_retry_respects_delay_without_duplicate_results():
    calls = []
    sleeps = []

    def request(url):
        calls.append(url)
        if len(calls) == 1:
            raise SourceTransientError("throttled", retry_after=3)
        return json.dumps({"Items": [item()]}).encode()

    rows = fetch(request, sleep=sleeps.append, jitter=lambda _a, _b: 0.0)
    assert len(rows) == 1
    assert sleeps == [3]
    with pytest.raises(SourceIncompleteError, match="row limit"):
        fetch(lambda _: json.dumps({"Items": [item(), item()]}).encode(), max_rows=1)
