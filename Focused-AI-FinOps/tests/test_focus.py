from datetime import UTC, datetime

import pytest

from unified_ai_finops.focus import assess_observation, get_version_evidence
from unified_ai_finops.models import SourceScope, UsageObservation


def observation(**values):
    return UsageObservation(
        scope=SourceScope(tenant_id="tenant", resource_id="resource", source="otel"),
        native_id="span",
        observed_at=datetime(2026, 12, 1, tzinfo=UTC),
        rule_id="otel-genai-span",
        rule_version="1",
        **values,
    )


@pytest.mark.parametrize("version", ["1.3", "1.4", "1.5"])
def test_observation_is_not_financial_data_or_conformance(version):
    report = assess_observation(
        observation(input_tokens=0, output_tokens=None, model="model"), version
    )
    assert report.classification == "operational"
    assert report.conformance == "not_assessed"
    assert report.version.version == version
    assert report.normalization_rule_id == "otel-genai-span"
    assert "BilledCost" in report.version.unavailable_billing_fields
    present = {item.candidate.source_field: item.source_value_present for item in report.candidates}
    assert present["input_tokens"] is True
    assert present["output_tokens"] is False


def test_version_specific_model_candidate_requires_billing_evidence():
    for version in ("1.3", "1.4"):
        assert all(
            "SkuPriceDetails" not in c.target for c in get_version_evidence(version).candidates
        )
    report = assess_observation(observation(model="model"), "1.5")
    candidate = next(c for c in report.candidates if c.candidate.source_field == "model")
    assert candidate.source_value_present
    assert candidate.candidate.target == "SkuPriceDetails.ModelId"
    assert "billing evidence" in candidate.candidate.condition
    assert "SKU" in report.version.note


def test_derived_input_is_not_presented_as_reported():
    report = assess_observation(observation(input_tokens=42, derived_input=True), "1.5")
    assert report.input_derived
    assert report.candidates[0].source_value_present
    assert report.conformance == "not_assessed"


@pytest.mark.parametrize("version", ["1.2", "1.6", "v1.5", "", "1.5 "])
def test_unknown_versions_fail_closed(version):
    with pytest.raises(ValueError, match="unsupported FOCUS version"):
        assess_observation(observation(), version)
