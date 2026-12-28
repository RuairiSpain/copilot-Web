"""Fail-closed, effective-dated cost-center attribution."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from .models import CostCenterAssignment, IdentityRef


def resolve_verified_entra_caller(
    *,
    tenant_id: str,
    caller_object_id: str | None,
    candidates: Iterable[IdentityRef],
) -> tuple[IdentityRef | None, Literal["resolved", "unknown", "ambiguous"]]:
    """Match an object ID only against independently verified, time-valid identities.

    The caller must establish the authority and effective time of each supplied
    identity. The observed object ID alone does not establish a principal type.
    """
    try:
        tenant_uuid = UUID(tenant_id)
        caller_uuid = UUID(caller_object_id) if caller_object_id is not None else None
        if tenant_uuid.int == 0 or (caller_uuid is not None and caller_uuid.int == 0):
            raise ValueError("nil object ID")
        tenant = str(tenant_uuid)
        caller = str(caller_uuid) if caller_uuid is not None else None
    except (ValueError, TypeError, AttributeError):
        raise ValueError("tenant and caller identifiers must be UUIDs") from None
    if caller is None:
        return None, "unknown"
    matches: set[IdentityRef] = set()
    namespaces = {
        ("entra", "user"),
        ("entra-service-principal-object", "application"),
        ("entra-agent-object", "agent"),
    }
    for candidate in candidates:
        if (candidate.namespace, candidate.kind) not in namespaces:
            continue
        try:
            candidate_tenant = str(UUID(candidate.tenant_id))
            candidate_subject = str(UUID(candidate.subject_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("verified Entra identities must use UUIDs") from None
        if candidate_tenant == tenant and candidate_subject == caller:
            matches.add(
                IdentityRef(
                    tenant_id=candidate_tenant,
                    namespace=candidate.namespace,
                    kind=candidate.kind,
                    subject_id=candidate_subject,
                )
            )
    if not matches:
        return None, "unknown"
    if len(matches) != 1:
        return None, "ambiguous"
    return next(iter(matches)), "resolved"


def resolve_cost_center(
    identities: Iterable[IdentityRef],
    assignments: Iterable[CostCenterAssignment],
    at: datetime,
) -> tuple[str | None, str]:
    if at.utcoffset() is None:
        raise ValueError("at must include a timezone")
    at = at.astimezone(UTC)
    qualified = set(identities)
    validated = tuple(
        CostCenterAssignment.model_validate(
            {name: getattr(item, name) for name in CostCenterAssignment.model_fields}
        )
        for item in assignments
    )
    matches = [
        item
        for item in validated
        if item.approved is True
        and item.identity in qualified
        and item.effective_from.astimezone(UTC) <= at < item.effective_to.astimezone(UTC)
    ]
    if not matches:
        return None, "unallocated"
    priority = min(item.priority for item in matches)
    best = [item for item in matches if item.priority == priority]
    if len(best) != 1:
        return None, "ambiguous"
    return best[0].cost_center, best[0].rule_id
