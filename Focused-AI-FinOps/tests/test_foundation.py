from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from unified_ai_finops.attribution import resolve_cost_center
from unified_ai_finops.models import CostCenterAssignment, IdentityRef, RetailRate, SourceScope
from unified_ai_finops.normalization import (
    normalize_api_usage,
    normalize_foundry_request,
    normalize_otel_span,
)
from unified_ai_finops.pricing import estimate_category

NOW = datetime(2026, 12, 1, tzinfo=UTC)
SCOPE = SourceScope(tenant_id="tenant-a", resource_id="/resource-a", source="foundry")


def normalize(protocol, usage):
    return normalize_api_usage(
        protocol=protocol,
        usage=usage,
        scope=SCOPE,
        native_id="example-request",
        observed_at=NOW,
    )


def test_openai_subsets_are_not_double_counted():
    record = normalize(
        "openai-chat-v1",
        {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "prompt_tokens_details": {"cached_tokens": 30},
            "completion_tokens_details": {"reasoning_tokens": 5},
        },
    )
    assert record.total_tokens == 120
    assert record.cache_read_tokens == 30
    assert record.reasoning_tokens == 5
    assert record.cache_write_tokens is None


def test_anthropic_requires_all_components_before_deriving_input():
    values = {
        "input_tokens": 200,
        "cache_read_input_tokens": 500,
        "cache_creation_input_tokens": 300,
        "output_tokens": 300,
    }
    record = normalize("anthropic-messages-v1", values)
    assert record.input_tokens == 1000
    assert record.total_tokens == 1300
    assert record.derived_input
    del values["cache_creation_input_tokens"]
    missing = normalize("anthropic-messages-v1", values)
    assert missing.input_tokens is None
    assert missing.cache_write_tokens is None
    assert missing.total_tokens is None


@pytest.mark.parametrize(
    "values",
    [
        {"input_tokens": True},
        {"input_tokens": -1},
        {"input_tokens": 1.5},
        {"input_tokens": 5, "input_tokens_details": {"cached_tokens": 6}},
        {"input_tokens": 5, "output_tokens": 3, "total_tokens": 9},
    ],
)
def test_invalid_or_inconsistent_usage_fails(values):
    with pytest.raises((ValueError, ValidationError)):
        normalize("openai-responses-v1", values)


def test_reported_zero_and_missing_are_distinct():
    record = normalize("openai-responses-v1", {"input_tokens": 0, "output_tokens": None})
    assert record.input_tokens == 0
    assert record.output_tokens is None
    assert record.total_tokens is None


def test_foundry_normalization_requires_matching_authorized_resource():
    row = {
        "Category": "RequestResponse",
        "ResourceId": "/RESOURCE-A",
        "TimeGenerated": "2026-12-01T00:00:00Z",
        "ModelName": "model-a",
        "PromptTokens": 100,
        "CompletionTokens": 20,
    }
    record = normalize_foundry_request(row=row, scope=SCOPE, native_id="verified-event")
    assert record.total_tokens == 120
    assert record.cache_read_tokens is None
    with pytest.raises(ValueError, match="authorized scope"):
        normalize_foundry_request(
            row=row | {"ResourceId": "/resource-b"}, scope=SCOPE, native_id="verified-event"
        )


@pytest.mark.parametrize("version", ["1.27.0", "1.30.0", "1.31.0", "1.32.0"])
def test_otel_span_retains_usage_without_message_content(version):
    scope = SourceScope(tenant_id="t", resource_id="r", source="otel")
    record = normalize_otel_span(
        attributes={
            "gen_ai.response.model": "model",
            "gen_ai.usage.input_tokens": 2,
            "gen_ai.usage.output_tokens": 3,
            "gen_ai.input.messages": "sensitive-content",
        },
        scope=scope,
        native_id="span-1",
        observed_at=NOW,
        schema_version=f"https://opentelemetry.io/schemas/{version}",
    )
    assert record.total_tokens == 5
    assert record.source_schema_version == f"https://opentelemetry.io/schemas/{version}"
    assert "sensitive-content" not in record.model_dump_json()


def test_otel_span_rejects_unknown_schemas_and_preserves_missing_counts():
    args = {
        "attributes": {"gen_ai.usage.input_tokens": 0},
        "scope": SourceScope(tenant_id="t", resource_id="r", source="otel"),
        "native_id": "span-1",
        "observed_at": NOW,
    }
    with pytest.raises(ValueError, match="unsupported OpenTelemetry schema"):
        normalize_otel_span(**args, schema_version="unknown")
    record = normalize_otel_span(**args, schema_version="https://opentelemetry.io/schemas/1.27.0")
    assert record.input_tokens == 0
    assert record.output_tokens is None
    assert record.total_tokens is None


def test_unknown_protocol_and_naive_time_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        normalize("unknown", {})
    with pytest.raises(ValidationError, match="timezone"):
        normalize_api_usage(
            protocol="openai-chat-v1",
            usage={},
            scope=SCOPE,
            native_id="id",
            observed_at=datetime(2026, 1, 1),
        )


def test_attribution_uses_qualified_ids_and_half_open_intervals():
    identity = IdentityRef(tenant_id="a", namespace="entra", kind="user", subject_id="123")
    other_tenant = identity.model_copy(update={"tenant_id": "b"})
    first = CostCenterAssignment(
        identity=identity,
        cost_center="one",
        effective_from=NOW,
        effective_to=NOW + timedelta(days=1),
        priority=1,
        rule_id="rule-one",
        approved=True,
    )
    second = first.model_copy(
        update={
            "cost_center": "two",
            "effective_from": NOW + timedelta(days=1),
            "effective_to": NOW + timedelta(days=2),
            "rule_id": "rule-two",
        }
    )
    assert resolve_cost_center([identity], [first, second], NOW) == ("one", "rule-one")
    assert resolve_cost_center([identity], [first, second], NOW + timedelta(days=1)) == (
        "two",
        "rule-two",
    )
    assert resolve_cost_center([other_tenant], [first], NOW) == (None, "unallocated")
    assert resolve_cost_center([identity], [first, first], NOW) == (None, "ambiguous")
    assert resolve_cost_center([identity], [first.model_copy(update={"approved": False})], NOW) == (
        None,
        "unallocated",
    )
    with pytest.raises(ValidationError):
        resolve_cost_center([identity], [first.model_copy(update={"approved": "false"})], NOW)
    with pytest.raises(ValidationError):
        CostCenterAssignment(
            identity=identity,
            cost_center="one",
            effective_from=NOW,
            effective_to=NOW + timedelta(days=1),
            priority=1,
            rule_id="rule",
            approved="true",
        )


def test_attribution_revalidates_copied_assignment_timestamps():
    identity = IdentityRef(tenant_id="a", namespace="entra", kind="user", subject_id="123")
    assignment = CostCenterAssignment(
        identity=identity,
        cost_center="one",
        effective_from=NOW,
        effective_to=NOW + timedelta(days=1),
        priority=1,
        rule_id="rule",
        approved=True,
    )
    forged = assignment.model_copy(update={"effective_from": datetime(2026, 12, 1)})
    with pytest.raises(ValidationError, match="timezone"):
        resolve_cost_center([identity], [forged], NOW)


def test_cost_center_interval_handles_dst_fold():
    zone = ZoneInfo("America/New_York")
    identity = IdentityRef(tenant_id="t", namespace="entra", kind="user", subject_id="id")
    assignment = CostCenterAssignment(
        identity=identity,
        cost_center="one",
        effective_from=datetime(2026, 11, 1, 1, 45, tzinfo=zone, fold=0),
        effective_to=datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1),
        priority=1,
        rule_id="rule",
        approved=True,
    )
    at = datetime(2026, 11, 1, 1, 0, tzinfo=zone, fold=1)
    assert resolve_cost_center([identity], [assignment], at) == ("one", "rule")
    with pytest.raises(ValidationError, match="nonempty"):
        CostCenterAssignment(
            identity=identity,
            cost_center="one",
            effective_from=assignment.effective_to,
            effective_to=assignment.effective_from,
            priority=1,
            rule_id="rule",
            approved=True,
        )


def test_retail_pricing_requires_unique_eligible_rate():
    rate = RetailRate(
        rate_id="retail-1",
        model="model-a",
        region="region-a",
        sku="sku-a",
        category="input",
        currency="USD",
        amount=Decimal("2.50"),
        tokens_per_unit=1_000_000,
        effective_from=NOW,
        effective_to=NOW + timedelta(days=1),
        snapshot_id="snapshot-1",
    )
    args = {
        "quantity": 200_000,
        "model": "model-a",
        "region": "region-a",
        "sku": "sku-a",
        "category": "input",
        "at": NOW,
    }
    assert estimate_category(**args, rates=[rate]) == (Decimal("0.50"), "retail-1")
    assert estimate_category(**args, rates=[rate, rate]) == (None, "rate_ambiguous")
    assert estimate_category(**(args | {"region": "other"}), rates=[rate]) == (
        None,
        "rate_unavailable",
    )
    assert estimate_category(**(args | {"quantity": None}), rates=[rate]) == (
        None,
        "usage_unavailable",
    )
