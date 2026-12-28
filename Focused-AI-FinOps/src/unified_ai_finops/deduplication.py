"""Conservative replay filtering for externally verified source-native IDs."""

from collections.abc import Iterable
from dataclasses import dataclass

from .models import UsageObservation


@dataclass(frozen=True)
class SourceKey:
    tenant_id: str
    resource_id: str
    source: str
    native_id: str


@dataclass(frozen=True)
class SourceConflict:
    key: SourceKey
    observations: tuple[UsageObservation, ...]


@dataclass(frozen=True)
class DeduplicationResult:
    observations: tuple[UsageObservation, ...]
    duplicate_count: int
    conflicts: tuple[SourceConflict, ...]


def deduplicate_verified_source_observations(
    observations: Iterable[UsageObservation],
) -> DeduplicationResult:
    """Collapse exact replays and quarantine differing records with the same key.

    The caller must establish that each native ID is stable and identifies one
    attempt at its source grain, and that keys use consistent canonical forms.
    This function cannot verify those assertions and never associates records
    across sources.
    """
    grouped: dict[SourceKey, list[UsageObservation]] = {}
    for observation in observations:
        key = SourceKey(
            tenant_id=observation.scope.tenant_id,
            resource_id=observation.scope.resource_id,
            source=observation.scope.source,
            native_id=observation.native_id,
        )
        grouped.setdefault(key, []).append(observation)

    accepted: list[UsageObservation] = []
    conflicts: list[SourceConflict] = []
    duplicate_count = 0
    for key, records in grouped.items():
        first = records[0]
        if any(record != first for record in records[1:]):
            conflicts.append(SourceConflict(key, tuple(records)))
            continue
        accepted.append(first)
        duplicate_count += len(records) - 1
    return DeduplicationResult(tuple(accepted), duplicate_count, tuple(conflicts))
