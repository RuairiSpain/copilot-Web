"""Opt-in organization-level Copilot usage report retrieval."""

from __future__ import annotations

import ipaddress
import json
import re
from datetime import date
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from hve_audit.github import GitHubClient

_MAX_REPORT_BYTES = 10_000_000
_MAX_REPORT_FILES = 16


class MetricsError(RuntimeError):
    """A safe error that does not expose a signed report URL."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _validate_download_host(host: str) -> str:
    host = host.casefold()
    if (
        len(host) > 253
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
        or "." not in host
        or ".." in host
    ):
        raise MetricsError("a trusted report download hostname is required")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    raise MetricsError("report download host must be a DNS hostname, not an IP address")


def _download_report(url: str, host: str) -> bytes:
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.hostname.casefold() == host
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and not parsed.fragment
        )
    except ValueError:
        raise MetricsError("report download URL is invalid") from None
    if not valid:
        raise MetricsError("report download URL does not match the trusted HTTPS host")
    request = Request(  # noqa: S310 - URL must match the administrator-specified HTTPS host.
        url, headers={"Accept": "application/x-ndjson, application/json"}
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            data = response.read(_MAX_REPORT_BYTES + 1)
    except (HTTPError, URLError, OSError, TimeoutError, HTTPException):
        raise MetricsError("report download failed or redirected") from None
    if len(data) > _MAX_REPORT_BYTES:
        raise MetricsError("report download exceeds the size limit")
    return data


def _records(content: bytes) -> list[dict[str, Any]]:
    try:
        text = content.decode("utf-8")
        try:
            parsed = json.loads(text)
            values = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            values = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (UnicodeDecodeError, ValueError) as exc:
        raise MetricsError("usage report is not valid JSON or NDJSON") from exc
    if not values or not all(isinstance(item, dict) for item in values):
        raise MetricsError("usage report has an invalid aggregate format")
    return values


def _count(record: dict[str, Any], key: str) -> int | None:
    value = record.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise MetricsError("usage report contains an invalid count")
    return value


def fetch_organization_metrics(
    client: GitHubClient, *, organization: str, download_host: str
) -> dict[str, Any]:
    host = _validate_download_host(download_host)
    if not re.fullmatch(r"[A-Za-z0-9-]+", organization):
        raise MetricsError("organization must be a valid GitHub organization name")
    _, response = client.request(
        "GET",
        f"/orgs/{quote(organization, safe='')}/copilot/metrics/reports/organization-28-day/latest",
    )
    if not isinstance(response, dict):
        raise MetricsError("usage report response is invalid")
    try:
        start = date.fromisoformat(response["report_start_day"])
        end = date.fromisoformat(response["report_end_day"])
    except (KeyError, TypeError, ValueError) as exc:
        raise MetricsError("usage report dates are invalid") from exc
    if (
        (end - start).days != 27
        or response["report_start_day"] != start.isoformat()
        or response["report_end_day"] != end.isoformat()
    ):
        raise MetricsError("usage report does not cover a 28-day window")
    links = response.get("download_links")
    if (
        not isinstance(links, list)
        or not 1 <= len(links) <= _MAX_REPORT_FILES
        or not all(isinstance(link, str) for link in links)
    ):
        raise MetricsError("usage report download links are unavailable")
    daily: dict[str, dict[str, Any]] = {}
    active_28d: int | None = None
    for link in links:
        for record in _records(_download_report(link, host)):
            if (
                record.get("report_start_day") != start.isoformat()
                or record.get("report_end_day") != end.isoformat()
                or not isinstance(record.get("day_totals"), list)
            ):
                raise MetricsError("usage report window or aggregate format is inconsistent")
            engagement = record.get("copilot_feature_engagement")
            if engagement is not None:
                if not isinstance(engagement, dict):
                    raise MetricsError("usage report engagement data is invalid")
                count = _count(engagement, "active_user_count")
                if count is not None:
                    if active_28d is not None and count != active_28d:
                        raise MetricsError("usage report has conflicting active-user counts")
                    active_28d = count
            for item in record["day_totals"]:
                if not isinstance(item, dict):
                    raise MetricsError("usage report daily aggregate is invalid")
                try:
                    day = date.fromisoformat(item["day"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise MetricsError("usage report day is invalid") from exc
                day_key = day.isoformat()
                if item["day"] != day_key or not start <= day <= end or day_key in daily:
                    raise MetricsError("usage report contains duplicate or out-of-range days")
                daily[day_key] = {
                    "day": day_key,
                    "daily_active_users": _count(item, "daily_active_users"),
                    "code_generation_activity_count": _count(
                        item, "code_generation_activity_count"
                    ),
                    "code_acceptance_activity_count": _count(
                        item, "code_acceptance_activity_count"
                    ),
                }
    if len(daily) != 28:
        raise MetricsError("usage report does not include every day in its 28-day window")
    return {
        "status": "available",
        "source": "github_organization_28_day_report",
        "report_start_day": start.isoformat(),
        "report_end_day": end.isoformat(),
        "distinct_active_users_28d": active_28d,
        "daily": [daily[day] for day in sorted(daily)],
    }
