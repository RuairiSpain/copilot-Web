import pytest

from unified_ai_finops.models import SourceScope
from unified_ai_finops.normalization import normalize_foundry_detailed
from unified_ai_finops.sources.foundry import DETAILED_COLUMNS

RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
SCOPE = SourceScope(tenant_id="tenant", resource_id=RESOURCE, source="foundry")


def row(**changes):
    fields = dict.fromkeys(DETAILED_COLUMNS)
    fields.update(
        Category="AzureOpenAIRequestUsage",
        ResourceId=RESOURCE,
        TimeGenerated="2026-12-01T00:00:00Z",
        ModelName="model",
    )
    fields.update(changes)
    return fields


def normalize(fields):
    return normalize_foundry_detailed(row=fields, scope=SCOPE, native_id="verified-attempt")


def test_short_context_uses_singletons_without_inventing_cache_semantics():
    item = normalize(row(PromptTokens=[1500], GeneratedTokens=[320], CachedTokens=[1024]))
    assert item.input_tokens == 1500
    assert item.output_tokens == 320
    assert item.cache_read_tokens is None
    assert item.total_tokens == 1820
    assert item.rule_id == "foundry-detailed-short"


def test_long_context_and_unknown_values_remain_distinct():
    item = normalize(row(LongContextPromptTokens=[0], LongContextGeneratedTokens=None))
    assert item.input_tokens == 0
    assert item.output_tokens is None
    assert item.rule_id == "foundry-detailed-long"
    unknown = normalize(row())
    assert unknown.input_tokens is None
    assert unknown.output_tokens is None
    assert unknown.rule_id == "foundry-detailed-unknown"


@pytest.mark.parametrize("value", [[], [1, 2], [None], [True], [-1], 5])
def test_ambiguous_or_invalid_arrays_are_rejected(value):
    with pytest.raises(ValueError):
        normalize(row(PromptTokens=value))


def test_mixed_contexts_missing_fields_and_wrong_scope_are_rejected():
    with pytest.raises(ValueError, match="mixes"):
        normalize(row(PromptTokens=[0], LongContextGeneratedTokens=[2]))
    missing = row()
    del missing["LongContextCachedTokens"]
    with pytest.raises(ValueError, match="missing"):
        normalize(missing)
    with pytest.raises(ValueError, match="scope"):
        normalize(row(ResourceId=RESOURCE + "-other"))
