"""Optional, read-only Microsoft Graph beta Copilot credit reports."""

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import SourceDeniedError, SourceError, SourceIncompleteError, SourceTransientError
from .http import read_bounded
from .retry import retry_after_seconds, retry_transient

PATH = "/beta/copilot/costManagement/usageReports/userUsageRecords"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
FIELDS = frozenset({"userId", "consumedQuantity", "unit", "sessionCount"})


@dataclass(frozen=True)
class GraphResult:
    data: bytes


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _select_user_credit(item: object) -> dict[str, object]:
    if not isinstance(item, dict):
        raise SourceError("Graph returned an invalid usage record")
    if item.get("unit") != "copilotCredit":
        raise SourceError("Graph returned an unsupported usage unit")
    selected = {key: value for key, value in item.items() if key in FIELDS}
    if not isinstance(selected.get("userId"), str) or len(selected["userId"]) > 1024:
        raise SourceError("Graph returned an invalid user identifier")
    for key in ("consumedQuantity", "sessionCount"):
        value = selected.get(key)
        if value is not None and (
            type(value) not in (int, Decimal) or not Decimal(value).is_finite()
        ):
            raise SourceError("Graph returned an invalid numeric field")
    return selected


def _request(url: str, token: str) -> GraphResult:
    request = Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with build_opener(_NoRedirect).open(request, timeout=30) as response:
            return GraphResult(read_bounded(response, source="Graph", limit=MAX_RESPONSE_BYTES))
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SourceDeniedError(f"Graph request failed with HTTP {exc.code}") from None
        if exc.code in (408, 429) or 500 <= exc.code <= 599:
            header = exc.headers.get("Retry-After") if exc.headers else None
            raise SourceTransientError(
                f"Graph request failed with HTTP {exc.code}",
                retry_after=retry_after_seconds(header, source="Graph"),
            ) from None
        raise SourceError(f"Graph request failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise SourceTransientError("Graph request failed due to a transport error") from None


def fetch_user_credits(
    *,
    enabled: bool = False,
    approved_person_level: bool = False,
    day: date,
    token: str,
    max_pages: int = 100,
    max_rows: int = 100_000,
    max_attempts: int = 3,
    request: Callable[[str, str], GraphResult] = _request,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> list[dict[str, object]]:
    """Fetch one complete UTC day or raise; never return partial results."""
    if type(enabled) is not bool or type(approved_person_level) is not bool:
        raise ValueError("Graph approval flags must be booleans")
    if enabled is not True or approved_person_level is not True:
        raise PermissionError("Graph beta and person-level collection require explicit approval")
    if day >= datetime.now(UTC).date():
        raise ValueError("Graph reporting requires a completed UTC day")
    if not token or "\n" in token or "\r" in token:
        raise ValueError("a valid Graph token is required")
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if type(max_rows) is not int or max_rows < 1:
        raise ValueError("max_rows must be a positive integer")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    filters = {"startDate": day.isoformat(), "endDate": (day + timedelta(days=1)).isoformat()}
    url = f"https://graph.microsoft.com{PATH}?{urlencode(filters)}"
    visited: set[str] = set()
    rows: list[dict[str, object]] = []
    for _ in range(max_pages):
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "graph.microsoft.com"
            or parsed.path != PATH
            or parsed.fragment
        ):
            raise SourceError("Graph returned an unsafe pagination URL")
        try:
            params = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            raise SourceError("Graph returned an invalid pagination query") from None
        if any(params.get(key) != [value] for key, value in filters.items()):
            raise SourceError("Graph pagination changed the requested time scope")
        if any(key not in {*filters, "$skiptoken", "$top"} for key in params):
            raise SourceError("Graph pagination added an unsupported filter")
        if url in visited:
            raise SourceError("Graph pagination loop detected")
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
            raise SourceError("Graph returned invalid JSON") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("value"), list):
            raise SourceError("Graph response does not contain usage records")
        for item in payload["value"]:
            selected = _select_user_credit(item)
            if len(rows) >= max_rows:
                raise SourceIncompleteError("Graph report exceeded the in-memory row limit")
            rows.append(selected)
        next_url = payload.get("@odata.nextLink")
        if next_url is None:
            return rows
        if not isinstance(next_url, str):
            raise SourceError("Graph returned an invalid pagination URL")
        url = next_url
    raise SourceIncompleteError("Graph report exceeded the page limit")
