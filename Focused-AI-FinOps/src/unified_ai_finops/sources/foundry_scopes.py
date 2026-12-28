"""Partition Foundry collection by explicitly configured tenant and workspace."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from .errors import SourceDeniedError, SourceError, SourceIncompleteError
from .foundry import RESOURCE_ID, DiagnosticCategory, fetch_partitioned_diagnostics


@dataclass(frozen=True)
class FoundryScope:
    tenant_id: str
    workspace_id: str
    resource_ids: tuple[str, ...]
    include_caller_object_id: bool = False
    category: DiagnosticCategory = "RequestResponse"


@dataclass(frozen=True)
class ScopeResult:
    scope: FoundryScope
    start: datetime
    end: datetime
    status: Literal["complete", "denied", "incomplete", "failed"]
    rows: tuple[dict[str, object], ...]


def collect_scopes(
    *,
    scopes: Sequence[FoundryScope],
    start: datetime,
    end: datetime,
    token_for_tenant: Callable[[str], str],
    fetch: Callable[..., list[dict[str, object]]] = fetch_partitioned_diagnostics,
) -> tuple[ScopeResult, ...]:
    """Collect independently without treating configuration as authorization."""
    seen: set[str] = set()
    canonical: list[FoundryScope] = []
    for scope in scopes:
        try:
            tenant, workspace = str(UUID(scope.tenant_id)), str(UUID(scope.workspace_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("tenant and workspace must be UUIDs") from None
        if not scope.resource_ids or any(not RESOURCE_ID.fullmatch(r) for r in scope.resource_ids):
            raise ValueError("at least one valid Foundry resource ID is required")
        if type(scope.include_caller_object_id) is not bool:
            raise ValueError("include_caller_object_id must be boolean")
        if scope.category not in ("RequestResponse", "AzureOpenAIRequestUsage"):
            raise ValueError("unsupported diagnostic category")
        if scope.category != "RequestResponse" and scope.include_caller_object_id:
            raise ValueError("caller object ID is supported only for RequestResponse")
        for resource in scope.resource_ids:
            key = resource.casefold()
            if key in seen:
                raise ValueError("Foundry resource appears in multiple scopes")
            seen.add(key)
        canonical.append(
            FoundryScope(
                tenant,
                workspace,
                scope.resource_ids,
                scope.include_caller_object_id,
                scope.category,
            )
        )
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("the query window must be timezone-aware and nonempty")
    if start.astimezone(UTC) >= end.astimezone(UTC):
        raise ValueError("the query window must be timezone-aware and nonempty")
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    results: list[ScopeResult] = []
    for scope in canonical:
        try:
            token = token_for_tenant(scope.tenant_id)
            rows = fetch(
                workspace_id=scope.workspace_id,
                resource_ids=scope.resource_ids,
                start=start,
                end=end,
                token=token,
                include_caller_object_id=scope.include_caller_object_id,
                category=scope.category,
            )
        except (PermissionError, SourceDeniedError):
            results.append(ScopeResult(scope, start, end, "denied", ()))
        except SourceIncompleteError:
            results.append(ScopeResult(scope, start, end, "incomplete", ()))
        except (SourceError, TimeoutError, ConnectionError):
            results.append(ScopeResult(scope, start, end, "failed", ()))
        else:
            results.append(ScopeResult(scope, start, end, "complete", tuple(rows)))
    return tuple(results)
