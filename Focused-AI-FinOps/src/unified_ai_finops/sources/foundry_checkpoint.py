"""Persist a completed Foundry collection result in a local snapshot ledger."""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid5

from ..ledger import CollectionAttempt, Snapshot, SnapshotLedger
from ._checkpoint import encode_envelope, store_outcome, validate_attempt_id
from .foundry import COLUMNS, DETAILED_COLUMNS, RESOURCE_ID, _validate_rows
from .foundry_scopes import FoundryScope, ScopeResult

PARTITION_NAMESPACE = UUID("5f8ee8ec-397b-4bb6-8a3c-6e86b9d8b27f")
MAX_ROWS = 100_000


def _validate_result(result: ScopeResult, *, require_completed_window: bool = True) -> ScopeResult:
    if result.status != "complete":
        raise ValueError("only complete Foundry scope results can be recorded")
    if len(result.rows) > MAX_ROWS:
        raise ValueError("Foundry result exceeds row limit")
    scope = result.scope
    try:
        tenant = str(UUID(scope.tenant_id))
        workspace = str(UUID(scope.workspace_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("tenant and workspace must be UUIDs") from None
    if not scope.resource_ids or any(not RESOURCE_ID.fullmatch(r) for r in scope.resource_ids):
        raise ValueError("at least one valid Foundry resource ID is required")
    resources = sorted(resource.lower() for resource in scope.resource_ids)
    if len(set(resources)) != len(resources):
        raise ValueError("duplicate Foundry resource ID")
    if type(scope.include_caller_object_id) is not bool:
        raise ValueError("include_caller_object_id must be boolean")
    if scope.category not in ("RequestResponse", "AzureOpenAIRequestUsage"):
        raise ValueError("unsupported diagnostic category")
    if scope.category != "RequestResponse" and scope.include_caller_object_id:
        raise ValueError("caller object ID is supported only for RequestResponse")
    if result.start.utcoffset() is None or result.end.utcoffset() is None:
        raise ValueError("the query window must be timezone-aware and nonempty")
    start, end = result.start.astimezone(UTC), result.end.astimezone(UTC)
    if start >= end or (require_completed_window and end > datetime.now(UTC)):
        raise ValueError("the query window must be timezone-aware and nonempty")

    columns = COLUMNS if scope.category == "RequestResponse" else DETAILED_COLUMNS
    if scope.include_caller_object_id:
        columns += ("CallerObjectId",)
    rows = []
    for row in result.rows:
        if not isinstance(row, dict) or set(row) != set(columns):
            raise ValueError("Foundry result has an unexpected row schema")
        rows.append([row[column] for column in columns])
    validated = _validate_rows(
        rows,
        resource_ids=resources,
        start=start,
        end=end,
        category=scope.category,
        include_caller_object_id=scope.include_caller_object_id,
    )
    return ScopeResult(
        FoundryScope(
            tenant, workspace, tuple(resources), scope.include_caller_object_id, scope.category
        ),
        start,
        end,
        "complete",
        tuple(validated),
    )


def _partition(scope: FoundryScope) -> dict[str, object]:
    return {
        "tenant_id": scope.tenant_id,
        "workspace_id": scope.workspace_id,
        "resource_ids": list(scope.resource_ids),
        "category": scope.category,
        "include_caller_object_id": scope.include_caller_object_id,
    }


def _snapshot_for(result: ScopeResult, artifact_id: str, revision: int) -> Snapshot:
    try:
        artifact = str(UUID(artifact_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("artifact_id must be a UUID") from None
    partition = _partition(result.scope)
    partition_name = json.dumps(partition, sort_keys=True, separators=(",", ":"))
    return Snapshot(
        source="foundry",
        partition_id=str(uuid5(PARTITION_NAMESPACE, partition_name)),
        start=result.start,
        end=result.end,
        revision=revision,
        artifact_id=artifact,
        row_count=len(result.rows),
    )


def record_foundry_scope(
    ledger: SnapshotLedger, result: ScopeResult, *, artifact_id: str, revision: int
) -> tuple[Snapshot, bool]:
    """Persist a validated complete-result envelope, not an authorization decision.

    The caller must independently verify collection completeness, source and
    tenant authorization, storage protection and permission to retain identifiers.
    No cross-source deduplication or late-data reconciliation is performed.
    """
    validated = _validate_result(result)
    snapshot = _snapshot_for(validated, artifact_id, revision)
    return snapshot, ledger.record_inline(snapshot, _encode_result(validated))


def _encode_result(validated: ScopeResult) -> bytes:
    return encode_envelope(
        {
            "schema": "foundry-diagnostics-snapshot/v1",
            "scope": _partition(validated.scope),
            "start": validated.start.isoformat(),
            "end": validated.end.isoformat(),
            "rows": validated.rows,
        }
    )


def _decode_result(payload: bytes) -> ScopeResult:
    try:
        envelope = json.loads(payload)
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"schema", "scope", "start", "end", "rows"}
            or envelope["schema"] != "foundry-diagnostics-snapshot/v1"
            or not isinstance(envelope["scope"], dict)
            or set(envelope["scope"])
            != {"tenant_id", "workspace_id", "resource_ids", "category", "include_caller_object_id"}
            or not isinstance(envelope["scope"]["resource_ids"], list)
            or not isinstance(envelope["rows"], list)
            or len(envelope["rows"]) > MAX_ROWS
        ):
            raise ValueError("invalid Foundry snapshot envelope")
        scope = envelope["scope"]
        result = ScopeResult(
            FoundryScope(
                scope["tenant_id"],
                scope["workspace_id"],
                tuple(scope["resource_ids"]),
                scope["include_caller_object_id"],
                scope["category"],
            ),
            datetime.fromisoformat(envelope["start"]),
            datetime.fromisoformat(envelope["end"]),
            "complete",
            tuple(envelope["rows"]),
        )
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError, KeyError):
        raise ValueError("invalid Foundry snapshot envelope") from None
    return _validate_result(result)


def read_foundry_scope(ledger: SnapshotLedger, artifact_id: str) -> ScopeResult:
    """Read a local Foundry snapshot and check its contents against ledger metadata."""
    validated = _decode_result(ledger.read_inline(artifact_id))
    snapshot = ledger.get(artifact_id)
    if snapshot != _snapshot_for(validated, artifact_id, snapshot.revision):
        raise ValueError("Foundry snapshot metadata does not match artifact")
    return validated


def record_foundry_outcome(
    ledger: SnapshotLedger,
    result: ScopeResult,
    *,
    attempt_id: str,
    artifact_id: str | None = None,
    revision: int = 1,
) -> tuple[CollectionAttempt, bool]:
    """Persist an outcome with its complete snapshot in one transaction.

    The caller must independently verify completeness and authority.
    """
    attempt = validate_attempt_id(attempt_id)
    if result.status not in ("complete", "denied", "incomplete", "failed"):
        raise ValueError("unsupported collection status")
    if result.status == "complete":
        if artifact_id is None:
            raise ValueError("complete outcomes require an artifact")
        validated = _validate_result(result)
        snapshot = _snapshot_for(validated, artifact_id, revision)
    else:
        if result.rows or artifact_id is not None:
            raise ValueError("noncomplete outcomes cannot contain rows or an artifact")
        empty_result = ScopeResult(result.scope, result.start, result.end, "complete", ())
        validated = _validate_result(empty_result, require_completed_window=False)
        snapshot = _snapshot_for(validated, attempt, 1)
    payload = _encode_result(validated) if result.status == "complete" else None
    return store_outcome(
        ledger, snapshot, attempt_id=attempt, status=result.status, payload=payload
    )
