"""Read public Azure retail price data without inventing SKU mappings."""

import json
import random
import re
import time
from collections.abc import Callable
from decimal import Decimal
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import SourceDeniedError, SourceError, SourceIncompleteError, SourceTransientError
from .http import read_bounded
from .retry import retry_after_seconds, retry_transient

SAFE_TEXT = re.compile(r"[A-Za-z0-9 ._-]{1,128}\Z")
TEXT_FIELDS = {
    "currencyCode",
    "armRegionName",
    "meterId",
    "meterName",
    "productName",
    "skuName",
    "serviceName",
    "unitOfMeasure",
    "type",
    "effectiveStartDate",
}
NUMBER_FIELDS = {"retailPrice", "unitPrice", "tierMinimumUnits"}
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(url: str) -> bytes:
    request = Request(url, method="GET")
    try:
        with build_opener(_NoRedirect).open(request, timeout=30) as response:
            return read_bounded(response, source="Retail prices", limit=MAX_RESPONSE_BYTES)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SourceDeniedError(f"Retail prices request failed with HTTP {exc.code}") from None
        if exc.code in (408, 429) or 500 <= exc.code <= 599:
            header = exc.headers.get("Retry-After") if exc.headers else None
            raise SourceTransientError(
                f"Retail prices request failed with HTTP {exc.code}",
                retry_after=retry_after_seconds(header, source="Retail prices"),
            ) from None
        raise SourceError(f"Retail prices request failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise SourceTransientError(
            "Retail prices request failed due to a transport error"
        ) from None


def fetch_retail_prices(
    *,
    region: str,
    service_name: str,
    max_pages: int = 100,
    max_rows: int = 100_000,
    max_attempts: int = 3,
    request: Callable[[str], bytes] = _request,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> list[dict[str, object]]:
    """Fetch one complete USD retail-price snapshot, or raise on partial results."""
    if not SAFE_TEXT.fullmatch(region) or not SAFE_TEXT.fullmatch(service_name):
        raise ValueError("invalid retail region or service name")
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if type(max_rows) is not int or max_rows < 1:
        raise ValueError("max_rows must be a positive integer")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    expression = f"armRegionName eq '{region}' and serviceName eq '{service_name}'"
    filters = {"$filter": expression, "currencyCode": "'USD'"}
    url = f"https://prices.azure.com/api/retail/prices?{urlencode(filters)}"
    visited: set[str] = set()
    rows: list[dict[str, object]] = []
    for _ in range(max_pages):
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc not in ("prices.azure.com", "prices.azure.com:443")
            or parsed.path != "/api/retail/prices"
            or parsed.fragment
        ):
            raise SourceError("Retail prices returned an unsafe pagination URL")
        try:
            params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            raise SourceError("Retail prices returned an invalid pagination query") from None
        if any(params.get(key) != [value] for key, value in filters.items()):
            raise SourceError("Retail prices pagination changed the requested scope")
        if any(key not in {*filters, "$skip"} for key in params):
            raise SourceError("Retail prices pagination added an unsupported filter")
        if url in visited:
            raise SourceError("Retail prices pagination loop detected")
        visited.add(url)
        try:
            data = retry_transient(
                lambda url=url: request(url), max_attempts=max_attempts, sleep=sleep, jitter=jitter
            )
            payload = json.loads(data, parse_float=Decimal)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise SourceError("Retail prices returned invalid JSON") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("Items"), list):
            raise SourceError("Retail prices response does not contain Items")
        for item in payload["Items"]:
            if not isinstance(item, dict):
                raise SourceError("Retail prices returned an invalid item")
            if (
                item.get("currencyCode") != "USD"
                or item.get("armRegionName") != region
                or item.get("serviceName") != service_name
            ):
                raise SourceError("Retail prices returned an item outside the requested scope")
            selected = {
                key: value for key, value in item.items() if key in TEXT_FIELDS | NUMBER_FIELDS
            }
            for key, value in selected.items():
                if value is None:
                    continue
                if key in TEXT_FIELDS:
                    if not isinstance(value, str) or len(value) > 1024:
                        raise SourceError("Retail prices returned an invalid text field")
                elif type(value) not in (int, Decimal) or not Decimal(value).is_finite():
                    raise SourceError("Retail prices returned an invalid numeric field")
            if len(rows) >= max_rows:
                raise SourceIncompleteError("Retail prices exceeded the in-memory row limit")
            rows.append(selected)
        next_url = payload.get("NextPageLink")
        if next_url is None:
            return rows
        if not isinstance(next_url, str):
            raise SourceError("Retail prices returned an invalid pagination URL")
        url = next_url
    raise SourceIncompleteError("Retail prices snapshot exceeded the page limit")
