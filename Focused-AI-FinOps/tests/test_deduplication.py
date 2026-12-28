from datetime import UTC, datetime

from unified_ai_finops.deduplication import deduplicate_verified_source_observations
from unified_ai_finops.models import SourceScope, UsageObservation


def observation(source="foundry", tenant="tenant-a", resource="resource-a", native_id="attempt-1"):
    return UsageObservation(
        scope=SourceScope(tenant_id=tenant, resource_id=resource, source=source),
        native_id=native_id,
        observed_at=datetime(2026, 1, 1, tzinfo=UTC),
        rule_id="synthetic",
        rule_version="1",
        input_tokens=10,
        output_tokens=5,
    )


def test_identical_replays_collapse_but_source_and_scope_remain_separate():
    first = observation()
    distinct = (
        observation(source="otel"),
        observation(tenant="tenant-b"),
        observation(resource="resource-b"),
        observation(native_id="attempt-2"),
    )
    result = deduplicate_verified_source_observations([first, first, *distinct])
    assert result.observations == (first, *distinct)
    assert result.duplicate_count == 1
    assert result.conflicts == ()


def test_conflicting_revisions_are_quarantined_instead_of_chosen():
    first = observation()
    correction = first.model_copy(update={"input_tokens": 11})
    unrelated = observation(native_id="attempt-2")
    result = deduplicate_verified_source_observations([first, first, correction, unrelated])
    assert result.observations == (unrelated,)
    assert result.duplicate_count == 0
    assert len(result.conflicts) == 1
    assert result.conflicts[0].key.native_id == first.native_id
    assert result.conflicts[0].observations == (first, first, correction)
