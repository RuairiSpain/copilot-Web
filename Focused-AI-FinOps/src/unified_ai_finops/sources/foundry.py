"""Read a single scoped Foundry diagnostics window from Azure Monitor Logs."""

import json
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import IncompleteRead
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from .errors import SourceDeniedError, SourceError, SourceIncompleteError, SourceTransientError
from .http import read_bounded
from .retry import retry_after_seconds

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
RESOURCE_ID = re.compile(
    r"/subscriptions/[A-Za-z0-9-]+/resourceGroups/[A-Za-z0-9._()\-]+"
    r"/providers/Microsoft\.CognitiveServices/accounts/[A-Za-z0-9._-]+\Z",
    re.IGNORECASE,
)
COLUMNS = (
    "TimeGenerated",
    "ResourceId",
    "Category",
    "CorrelationId",
    "ModelName",
    "ModelDeploymentName",
    "PromptTokens",
    "CompletionTokens",
    "CachedTokens",
    "CacheWriteTokens",
    "CacheWriteTokens12h",
    "GeneratedTokens",
)
DETAILED_FIELDS = (
    ("PromptTokens", "promptTokens"),
    ("CachedTokens", "cachedTokens"),
    ("CacheWriteTokens", "cacheWriteTokens"),
    ("CacheWriteTokens12h", "cacheWriteTokens12h"),
    ("GeneratedTokens", "generatedTokens"),
    ("LongContextPromptTokens", "longContextPromptTokens"),
    ("LongContextCachedTokens", "longContextCachedTokens"),
    ("LongContextCacheWriteTokens", "longContextCacheWriteTokens"),
    ("LongContextCacheWriteTokens12h", "longContextCacheWriteTokens12h"),
    ("LongContextGeneratedTokens", "longContextGeneratedTokens"),
)
DETAILED_COLUMNS = COLUMNS[:6] + tuple(name for name, _ in DETAILED_FIELDS)
DiagnosticCategory = Literal["RequestResponse", "AzureOpenAIRequestUsage"]


@dataclass(frozen=True)
class LogResult:
    data: bytes


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _completed_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("the query window must be timezone-aware and nonempty")
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    if start >= end:
        raise ValueError("the query window must be timezone-aware and nonempty")
    if end > datetime.now(UTC):
        raise ValueError("the query window must be complete before collection")
    return start, end


def _retry_after_seconds(value: str | None) -> float | None:
    return retry_after_seconds(value, source="Azure Monitor")


def _request(workspace_id: str, token: str, body: bytes) -> LogResult:
    url = f"https://api.loganalytics.azure.com/v1/workspaces/{quote(workspace_id)}/query"
    request = Request(
        url,
        data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=60) as response:
            return LogResult(
                read_bounded(response, source="Azure Monitor", limit=MAX_RESPONSE_BYTES)
            )
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SourceDeniedError(f"Azure Monitor query failed with HTTP {exc.code}") from None
        if exc.code in (408, 429) or 500 <= exc.code <= 599:
            retry_after = (
                _retry_after_seconds(exc.headers.get("Retry-After")) if exc.headers else None
            )
            raise SourceTransientError(
                f"Azure Monitor query failed with HTTP {exc.code}", retry_after=retry_after
            ) from None
        raise SourceError(f"Azure Monitor query failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise SourceTransientError("Azure Monitor query failed due to a transport error") from None


def fetch_diagnostics(
    *,
    workspace_id: str,
    resource_ids: Sequence[str],
    start: datetime,
    end: datetime,
    token: str,
    include_caller_object_id: bool = False,
    category: DiagnosticCategory = "RequestResponse",
    request: Callable[[str, str, bytes], LogResult] = _request,
) -> list[dict[str, object]]:
    """Fetch a complete, explicitly scoped window; reject partial query results."""
    try:
        UUID(workspace_id)
    except ValueError:
        raise ValueError("workspace_id must be a UUID") from None
    if not resource_ids or any(not RESOURCE_ID.fullmatch(item) for item in resource_ids):
        raise ValueError("at least one valid Foundry resource ID is required")
    start, end = _completed_window(start, end)
    if not token or "\n" in token or "\r" in token:
        raise ValueError("a valid Azure Monitor token is required")
    if type(include_caller_object_id) is not bool:
        raise ValueError("include_caller_object_id must be boolean")
    if category not in ("RequestResponse", "AzureOpenAIRequestUsage"):
        raise ValueError("unsupported diagnostic category")
    if category != "RequestResponse" and include_caller_object_id:
        raise ValueError("caller object ID is supported only for RequestResponse")
    resources = ",".join(json.dumps(item.lower()) for item in resource_ids)
    start_utc = start.astimezone(UTC).isoformat().replace("+00:00", "Z")
    end_utc = end.astimezone(UTC).isoformat().replace("+00:00", "Z")
    query = (
        "AzureDiagnostics\n"
        f'| where Category == "{category}"\n'
        f"| where tolower(_ResourceId) in ({resources})\n"
        f"| where TimeGenerated >= datetime({start_utc}) "
        f"and TimeGenerated < datetime({end_utc})\n"
        "| extend p = parse_json(properties_s)\n"
        "| project TimeGenerated, ResourceId = _ResourceId, Category, "
        "CorrelationId = tostring(CorrelationId), ModelName = tostring(p.modelName), "
        "ModelDeploymentName = tostring(p.modelDeploymentName)"
    )
    if category == "RequestResponse":
        query += (
            ", PromptTokens = p.promptTokens, CompletionTokens = p.completionTokens, "
            "CachedTokens = p.cachedTokens, CacheWriteTokens = p.cacheWriteTokens, "
            "CacheWriteTokens12h = p.cacheWriteTokens12h, GeneratedTokens = p.generatedTokens"
        )
        expected_columns = COLUMNS
    else:
        query += "".join(f", {name} = p.{field}" for name, field in DETAILED_FIELDS)
        expected_columns = DETAILED_COLUMNS
    if include_caller_object_id:
        query += ", CallerObjectId = tostring(p.callerObjectId)"
        expected_columns += ("CallerObjectId",)
    body = json.dumps(
        {"query": query, "timespan": f"{start.isoformat()}/{end.isoformat()}"}
    ).encode()
    result = request(workspace_id, token, body)
    try:
        payload = json.loads(result.data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise SourceError("Azure Monitor returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise SourceError("Azure Monitor query was unsuccessful")
    if "error" in payload:
        error = payload["error"]
        if isinstance(error, dict) and error.get("code") == "PartialError":
            raise SourceIncompleteError("Azure Monitor query returned partial results")
        raise SourceError("Azure Monitor query was unsuccessful")
    tables = payload.get("tables")
    if not isinstance(tables, list) or len(tables) != 1 or not isinstance(tables[0], dict):
        raise SourceError("Azure Monitor returned an unexpected table shape")
    table = tables[0]
    columns = table.get("columns")
    rows = table.get("rows")
    if (
        not isinstance(columns, list)
        or [col.get("name") if isinstance(col, dict) else None for col in columns]
        != list(expected_columns)
        or not isinstance(rows, list)
    ):
        raise SourceError("Azure Monitor returned an unexpected schema")
    return _validate_rows(
        rows,
        resource_ids=resource_ids,
        start=start,
        end=end,
        category=category,
        include_caller_object_id=include_caller_object_id,
    )


def _validate_rows(
    rows: Sequence[list[object]],
    *,
    resource_ids: Sequence[str],
    start: datetime,
    end: datetime,
    category: DiagnosticCategory,
    include_caller_object_id: bool,
) -> list[dict[str, object]]:
    expected_columns = COLUMNS if category == "RequestResponse" else DETAILED_COLUMNS
    if include_caller_object_id:
        expected_columns += ("CallerObjectId",)
    allowed = {item.lower() for item in resource_ids}
    output = []
    for raw_row in rows:
        if not isinstance(raw_row, list) or len(raw_row) != len(expected_columns):
            raise SourceError("Azure Monitor returned an invalid row")
        row = raw_row.copy()
        if not isinstance(row[0], str):
            raise SourceError("Azure Monitor returned an invalid timestamp")
        try:
            observed_at = datetime.fromisoformat(row[0])
        except ValueError:
            raise SourceError("Azure Monitor returned an invalid timestamp") from None
        if observed_at.utcoffset() is None or not start <= observed_at < end:
            raise SourceError("Azure Monitor returned a row outside the requested window")
        if not isinstance(row[1], str) or row[1].lower() not in allowed:
            raise SourceError("Azure Monitor returned an unauthorized resource")
        if row[2] != category:
            raise SourceError("Azure Monitor returned an unauthorized category")
        if any(
            value is not None and (not isinstance(value, str) or len(value) > 1024)
            for value in row[3:6]
        ):
            raise SourceError("Azure Monitor returned an invalid text field")
        token_end = len(COLUMNS) if category == "RequestResponse" else len(DETAILED_COLUMNS)
        for index, value in enumerate(row[6:token_end], start=6):
            if value is not None:
                if category == "AzureOpenAIRequestUsage" and not isinstance(value, list):
                    raise SourceError("Azure Monitor returned an invalid token array")
                if category == "RequestResponse" and index < 8 and type(value) is not int:
                    raise SourceError("Azure Monitor returned an invalid token field")
                values = value if isinstance(value, list) else [value]
                if any(type(item) is not int or item < 0 for item in values):
                    raise SourceError("Azure Monitor returned an invalid token field")
                if isinstance(value, list):
                    row[index] = list(value)
        if include_caller_object_id:
            caller = row[-1]
            if caller in (None, ""):
                row[-1] = None
            else:
                try:
                    parsed_caller = UUID(caller)
                    if parsed_caller.int == 0:
                        raise ValueError("nil object ID")
                    row[-1] = str(parsed_caller)
                except (ValueError, TypeError, AttributeError):
                    raise SourceError(
                        "Azure Monitor returned an invalid caller object ID"
                    ) from None
        output.append(dict(zip(expected_columns, row, strict=True)))
    return output


def fetch_partitioned_diagnostics(
    *,
    workspace_id: str,
    resource_ids: Sequence[str],
    start: datetime,
    end: datetime,
    token: str,
    include_caller_object_id: bool = False,
    category: DiagnosticCategory = "RequestResponse",
    max_window: timedelta = timedelta(hours=1),
    min_window: timedelta = timedelta(seconds=1),
    max_windows: int = 1024,
    max_attempts: int = 3,
    max_rows: int = 100_000,
    request: Callable[[str, str, bytes], LogResult] = _request,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> list[dict[str, object]]:
    """Return all bounded windows or fail without exposing a partial result."""
    start, end = _completed_window(start, end)
    if min_window <= timedelta(0) or max_window < min_window:
        raise ValueError("window bounds must be positive and ordered")
    if any(type(n) is not int or n < 1 for n in (max_windows, max_attempts, max_rows)):
        raise ValueError("limits must be positive integers")
    if max_attempts > 10:
        raise ValueError("max_attempts cannot exceed 10")
    windows: list[tuple[datetime, datetime]] = []
    cursor = start
    while cursor < end:
        if len(windows) >= max_windows:
            raise SourceIncompleteError("Azure Monitor exceeded the window limit")
        next_cursor = cursor + min(max_window, end - cursor)
        windows.append((cursor, next_cursor))
        cursor = next_cursor

    pending = list(reversed(windows))
    issued = 0
    rows: list[dict[str, object]] = []
    while pending:
        left, right = pending.pop()
        issued += 1
        if issued > max_windows:
            raise SourceIncompleteError("Azure Monitor exceeded the window limit")
        page: list[dict[str, object]] | None = None
        for attempt in range(max_attempts):
            try:
                page = fetch_diagnostics(
                    workspace_id=workspace_id,
                    resource_ids=resource_ids,
                    start=left,
                    end=right,
                    token=token,
                    include_caller_object_id=include_caller_object_id,
                    category=category,
                    request=request,
                )
                break
            except SourceTransientError as exc:
                if attempt + 1 == max_attempts:
                    raise
                if exc.retry_after is not None and exc.retry_after > 30:
                    raise
                sleep(max(exc.retry_after or 0.0, jitter(0.0, min(30.0, 2.0**attempt))))
            except SourceIncompleteError:
                midpoint = left + (right - left) // 2
                if midpoint - left < min_window or right - midpoint < min_window:
                    raise SourceIncompleteError(
                        "Azure Monitor window remains incomplete at the minimum size"
                    ) from None
                pending.extend(((midpoint, right), (left, midpoint)))
                break
        else:
            raise AssertionError("unreachable retry state")
        if page is not None:
            if len(rows) + len(page) > max_rows:
                raise SourceIncompleteError("Azure Monitor exceeded the in-memory row limit")
            rows.extend(page)
    return rows
