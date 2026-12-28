"""Optional, scoped current cost-center metadata from Microsoft Graph."""

import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from ..models import IdentityRef
from .errors import SourceDeniedError, SourceError, SourceTransientError
from .http import read_bounded
from .retry import retry_after_seconds, retry_transient

MAX_RESPONSE_BYTES = 64 * 1024


@dataclass(frozen=True)
class DirectoryCostCenter:
    identity: IdentityRef
    observed_at: datetime
    cost_center: str | None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(url: str, token: str) -> bytes:
    request = Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with build_opener(_NoRedirect).open(request, timeout=30) as response:
            return read_bounded(response, source="Graph directory", limit=MAX_RESPONSE_BYTES)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SourceDeniedError(
                f"Graph directory request failed with HTTP {exc.code}"
            ) from None
        if exc.code in (408, 429) or 500 <= exc.code <= 599:
            header = exc.headers.get("Retry-After") if exc.headers else None
            raise SourceTransientError(
                f"Graph directory request failed with HTTP {exc.code}",
                retry_after=retry_after_seconds(header, source="Graph directory"),
            ) from None
        raise SourceError(f"Graph directory request failed with HTTP {exc.code}") from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise SourceTransientError(
            "Graph directory request failed due to a transport error"
        ) from None


def fetch_user_cost_center(
    *,
    enabled: bool = False,
    approved_person_level: bool = False,
    tenant_id: str,
    user_id: str,
    token: str,
    max_attempts: int = 3,
    request: Callable[[str, str], bytes] = _request,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> DirectoryCostCenter:
    """Read one explicitly identified user's current directory cost center.

    Feature flags do not authenticate consent. The caller must enforce source
    authorization, tenant scope and approved person-level access independently.
    """
    if type(enabled) is not bool or type(approved_person_level) is not bool:
        raise ValueError("directory approval flags must be booleans")
    if enabled is not True or approved_person_level is not True:
        raise PermissionError("directory and person-level collection require explicit enablement")
    try:
        tenant = str(UUID(tenant_id))
        user = str(UUID(user_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("tenant and user identifiers must be UUIDs") from None
    if not token or "\n" in token or "\r" in token:
        raise ValueError("a valid Graph token is required")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts must be between 1 and 10")
    query = urlencode({"$select": "id,employeeOrgData"})
    url = f"https://graph.microsoft.com/v1.0/users/{user}?{query}"
    try:
        data = retry_transient(
            lambda: request(url, token), max_attempts=max_attempts, sleep=sleep, jitter=jitter
        )
        payload = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise SourceError("Graph directory returned invalid JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
        raise SourceError("Graph directory returned an invalid user")
    try:
        result_id = str(UUID(payload["id"]))
    except ValueError:
        raise SourceError("Graph directory returned an invalid user") from None
    if result_id != user:
        raise SourceError("Graph directory returned a different user")
    metadata = payload.get("employeeOrgData")
    if metadata is not None and not isinstance(metadata, dict):
        raise SourceError("Graph directory returned invalid organization data")
    cost_center = metadata.get("costCenter") if metadata is not None else None
    if cost_center is not None and (
        not isinstance(cost_center, str) or not cost_center.strip() or len(cost_center) > 256
    ):
        raise SourceError("Graph directory returned an invalid cost center")
    return DirectoryCostCenter(
        identity=IdentityRef(tenant_id=tenant, namespace="entra", kind="user", subject_id=user),
        observed_at=datetime.now(UTC),
        cost_center=cost_center,
    )
