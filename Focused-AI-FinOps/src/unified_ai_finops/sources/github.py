"""Read-only GitHub enterprise or organization billing reports."""

import json
import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from http.client import IncompleteRead
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .errors import SourceDeniedError, SourceError, SourceIncompleteError, SourceTransientError
from .http import read_bounded
from .retry import retry_after_seconds, retry_transient

ScopeKind = Literal["enterprise", "organization"]
ReportKind = Literal["ai_credit", "premium_request"]
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,98}[A-Za-z0-9])?\Z")
FIELDS = frozenset(
    {
        "product",
        "sku",
        "model",
        "unitType",
        "pricePerUnit",
        "grossQuantity",
        "grossAmount",
        "discountQuantity",
        "discountAmount",
        "netQuantity",
        "netAmount",
        "tokenInput",
        "tokenOutput",
        "tokenImageInput",
        "tokenImageOutput",
        "tokenCacheRead",
        "tokenCacheWrite",
    }
)
TOKEN_FIELDS = frozenset(
    {
        "tokenInput",
        "tokenOutput",
        "tokenImageInput",
        "tokenImageOutput",
        "tokenCacheRead",
        "tokenCacheWrite",
    }
)
REQUIRED_FIELDS = FIELDS - TOKEN_FIELDS
TOKEN_START = date(2026, 12, 1)


@dataclass(frozen=True)
class HttpResult:
    data: bytes
    link: str | None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(url: str, token: str) -> HttpResult:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2026-03-10",
        },
        method="GET",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=30) as response:
            data = read_bounded(response, source="GitHub", limit=MAX_RESPONSE_BYTES)
            return HttpResult(data=data, link=response.headers.get("Link"))
    except HTTPError as exc:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if exc.code == 403 and retry_after is not None:
            raise SourceTransientError(
                "GitHub request was throttled",
                retry_after=retry_after_seconds(retry_after, source="GitHub"),
            ) from None
        if exc.code == 403 and exc.headers and exc.headers.get("X-RateLimit-Remaining") == "0":
            reset = exc.headers.get("X-RateLimit-Reset")
            if reset is not None and (
                not reset.isascii() or not reset.isdigit() or len(reset) > 12
            ):
                raise SourceError("GitHub returned an invalid rate-limit reset") from None
            delay = max(0.0, int(reset) - time.time()) if reset is not None else 31.0
            raise SourceTransientError("GitHub rate limit exhausted", retry_after=delay) from None
        if exc.code in (401, 403):
            raise SourceDeniedError(f"GitHub request failed with HTTP {exc.code}") from None
        if exc.code in (408, 429) or 500 <= exc.code <= 599:
            raise SourceTransientError(
                f"GitHub request failed with HTTP {exc.code}",
                retry_after=retry_after_seconds(retry_after, source="GitHub"),
            ) from None
        raise SourceError(f"GitHub request failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise SourceTransientError("GitHub request failed due to a transport error") from None


def _next_link(header: str | None) -> str | None:
    if not header:
        return None
    links = []
    for item in header.split(","):
        match = re.fullmatch(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"\s*', item)
        if not match:
            raise SourceError("GitHub returned an invalid pagination header")
        if match.group(2) == "next":
            links.append(match.group(1))
    if len(links) > 1:
        raise SourceError("GitHub returned multiple next-page links")
    return links[0] if links else None


def _validate_page_url(url: str, path: str, filters: Mapping[str, str]) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "api.github.com"
        or parsed.path != path
        or parsed.fragment
    ):
        raise SourceError("GitHub returned an unsafe pagination URL")
    try:
        params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise SourceError("GitHub returned an invalid pagination query") from None
    if any(params.get(key) != [value] for key, value in filters.items()):
        raise SourceError("GitHub pagination changed the requested time scope")
    if any(key not in {*filters, "page", "per_page"} for key in params):
        raise SourceError("GitHub pagination added an unsupported filter")


def _select_item(
    item: object, *, report: ReportKind, day: date, cost_center_id: str | None
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise SourceError("GitHub returned an invalid usage item")
    if any(key not in item or item[key] is None for key in REQUIRED_FIELDS):
        raise SourceError("GitHub usage item is missing required fields")
    selected = {key: value for key, value in item.items() if key in FIELDS}
    for key, value in selected.items():
        if value is None:
            continue
        if key in {"product", "sku", "model", "unitType"}:
            if not isinstance(value, str) or len(value) > 1024:
                raise SourceError("GitHub returned an invalid text field")
        elif key in TOKEN_FIELDS:
            if type(value) is not int or not 0 <= value <= 2**63 - 1:
                raise SourceError("GitHub returned an invalid token field")
        elif type(value) not in (int, Decimal) or not Decimal(value).is_finite():
            raise SourceError("GitHub returned an invalid numeric field")
    if report != "ai_credit" and any(key in selected for key in TOKEN_FIELDS):
        raise SourceError("GitHub returned token fields for an unsupported report")
    if report == "ai_credit" and day < TOKEN_START:
        for key in TOKEN_FIELDS:
            if key in selected:
                selected[key] = None
        selected["tokenUsageStatus"] = "historically_incomplete"
    elif any(selected.get(key) is not None for key in TOKEN_FIELDS):
        selected["tokenUsageStatus"] = "reported_not_validated"
    else:
        selected["tokenUsageStatus"] = "not_reported"
    if cost_center_id is not None:
        selected["sourceCostCenterId"] = cost_center_id
    return selected


def _validate_completed_day(day: date) -> None:
    if type(day) is not date or day >= datetime.now(UTC).date():
        raise ValueError("GitHub reporting requires a completed UTC day")


def fetch_usage(
    *,
    scope_kind: ScopeKind,
    scope_name: str,
    report: ReportKind,
    day: date,
    token: str,
    cost_center_id: str | None = None,
    max_pages: int = 100,
    max_rows: int = 100_000,
    max_attempts: int = 3,
    request: Callable[[str, str], HttpResult] = _request,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> list[dict[str, Any]]:
    """Fetch one complete daily report or fail without returning partial results."""
    _validate_completed_day(day)
    if scope_kind not in ("enterprise", "organization"):
        raise ValueError("unsupported GitHub scope")
    if report not in ("ai_credit", "premium_request"):
        raise ValueError("unsupported GitHub report")
    if not SLUG.fullmatch(scope_name):
        raise ValueError("invalid GitHub scope name")
    if cost_center_id is not None:
        if scope_kind != "enterprise":
            raise ValueError("cost-center filtering requires an enterprise scope")
        try:
            cost_center_id = str(UUID(cost_center_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("cost_center_id must be a UUID") from None
    if not token or "\n" in token or "\r" in token:
        raise ValueError("a valid GitHub token is required")
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if type(max_rows) is not int or max_rows < 1:
        raise ValueError("max_rows must be a positive integer")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    prefix = "enterprises" if scope_kind == "enterprise" else "organizations"
    path = f"/{prefix}/{scope_name}/settings/billing/{report}/usage"
    period_filters = {"year": str(day.year), "month": str(day.month), "day": str(day.day)}
    filters = dict(period_filters)
    if cost_center_id is not None:
        filters["cost_center_id"] = cost_center_id
    url = f"https://api.github.com{path}?{urlencode(filters)}"
    visited: set[str] = set()
    rows: list[dict[str, Any]] = []
    for _ in range(max_pages):
        _validate_page_url(url, path, filters)
        if url in visited:
            raise SourceError("GitHub pagination loop detected")
        visited.add(url)
        response = retry_transient(
            lambda url=url: request(url, token),
            max_attempts=max_attempts,
            sleep=sleep,
            jitter=jitter,
        )
        try:
            payload = json.loads(response.data, parse_float=Decimal)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise SourceError("GitHub returned invalid JSON") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("usageItems"), list):
            raise SourceError("GitHub response does not contain usageItems")
        period = payload.get("timePeriod")
        if not isinstance(period, dict) or any(
            type(period.get(key)) is not int or period[key] != int(value)
            for key, value in period_filters.items()
        ):
            raise SourceError("GitHub response does not confirm the requested day")
        scope_field = "enterprise" if scope_kind == "enterprise" else "organization"
        returned_scope = payload.get(scope_field)
        if (
            not isinstance(returned_scope, str)
            or returned_scope.casefold() != scope_name.casefold()
        ):
            raise SourceError("GitHub response does not confirm the requested scope")
        if cost_center_id is not None:
            center = payload.get("costCenter")
            try:
                returned_center = str(UUID(center["id"])) if isinstance(center, dict) else None
            except (KeyError, ValueError, TypeError, AttributeError):
                raise SourceError("GitHub response does not confirm the cost center") from None
            if returned_center != cost_center_id:
                raise SourceError("GitHub response does not confirm the cost center")
        for item in payload["usageItems"]:
            selected = _select_item(item, report=report, day=day, cost_center_id=cost_center_id)
            if len(rows) >= max_rows:
                raise SourceIncompleteError("GitHub report exceeded the in-memory row limit")
            rows.append(selected)
        next_url = _next_link(response.link)
        if next_url is None:
            return rows
        url = next_url
    raise SourceIncompleteError("GitHub report exceeded the page limit")
