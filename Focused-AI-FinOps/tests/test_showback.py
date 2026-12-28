from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext

import pytest

from unified_ai_finops.models import RetailRate, SourceScope, UsageObservation
from unified_ai_finops.pricing import estimate_foundry_showback

NOW = datetime(2026, 12, 1, tzinfo=UTC)
SKUS = {
    "input": "input-sku",
    "cache_read": "read-sku",
    "cache_write": "write-sku",
    "output": "output-sku",
}


def observation(**changes):
    values = {
        "scope": SourceScope(tenant_id="t", resource_id="r", source="foundry"),
        "native_id": "id",
        "observed_at": NOW,
        "model": "model",
        "rule_id": "test",
        "rule_version": "1",
        "input_tokens": 1_000_000,
        "cache_read_tokens": 200_000,
        "cache_write_tokens": 300_000,
        "output_tokens": 100_000,
    }
    return UsageObservation(**(values | changes))


def rate(category, amount, *, snapshot="snapshot"):
    return RetailRate(
        rate_id=category,
        model="model",
        region="region",
        sku=SKUS[category],
        category=category,
        currency="USD",
        amount=Decimal(amount),
        tokens_per_unit=1_000_000,
        effective_from=NOW,
        effective_to=NOW + timedelta(days=1),
        snapshot_id=snapshot,
    )


def estimate(observation, *, mode="separate_cache", skus=SKUS, rates=()):
    return estimate_foundry_showback(
        observation=observation,
        region="region",
        skus=skus,
        input_metering=mode,
        snapshot_id="snapshot",
        rates=rates,
    )


def test_separate_meter_estimation_does_not_double_count_cache_tokens():
    rates = [
        rate("input", "2"),
        rate("cache_read", "1"),
        rate("cache_write", "3"),
        rate("output", "4"),
    ]
    result = estimate(observation(), rates=rates)
    assert [line.quantity for line in result.lines] == [500_000, 200_000, 300_000, 100_000]
    assert result.known_amount_usd == Decimal("2.50")
    assert result.complete


def test_missing_cache_data_and_snapshot_rates_are_unpriced_not_zero():
    item = observation(cache_write_tokens=None)
    result = estimate(item, rates=[rate("cache_read", "1"), rate("output", "4", snapshot="other")])
    assert [line.status for line in result.lines] == [
        "usage_unavailable",
        "estimated",
        "usage_unavailable",
        "rate_unavailable",
    ]
    assert result.known_amount_usd == Decimal("0.20")
    assert not result.complete
    assert estimate(item).known_amount_usd is None


def test_inclusive_input_cannot_be_charged_again_for_cache():
    with pytest.raises(ValueError, match="separate cache SKUs"):
        estimate(observation(), mode="inclusive")
    result = estimate(
        observation(),
        mode="inclusive",
        skus={"input": "input-sku", "output": "output-sku"},
        rates=[rate("input", "2"), rate("output", "4")],
    )
    assert [line.quantity for line in result.lines] == [1_000_000, 100_000]
    assert result.known_amount_usd == Decimal("2.4")
    assert result.complete


def test_duplicate_rate_and_other_provider_are_not_priced():
    result = estimate(
        observation(),
        rates=[rate("input", "2"), rate("input", "2")],
    )
    assert result.lines[0].status == "rate_ambiguous"
    assert not result.complete
    with pytest.raises(ValueError, match="Foundry and OTel"):
        estimate(observation(scope=SourceScope(tenant_id="t", resource_id="r", source="github")))
    with pytest.raises(ValueError, match="USD"):
        estimate(observation(), rates=[rate("input", "2").model_copy(update={"currency": "EUR"})])


def test_estimation_does_not_inherit_the_callers_decimal_precision():
    rates = [rate("input", "2.123456789"), rate("output", "4.123456789")]
    with localcontext(prec=3):
        result = estimate(
            observation(),
            mode="inclusive",
            skus={"input": "input-sku", "output": "output-sku"},
            rates=rates,
        )
    assert result.known_amount_usd == Decimal("2.5358024679")


def test_repeating_rates_ignore_caller_decimal_traps_and_exponent_range():
    item = observation(
        input_tokens=1,
        cache_read_tokens=0,
        cache_write_tokens=0,
        output_tokens=1,
    )
    rates = [
        rate(category, "0.1").model_copy(update={"tokens_per_unit": 3})
        for category in ("input", "output")
    ]
    with localcontext() as context:
        context.prec = 2
        context.Emax = 2
        context.traps[Inexact] = True
        result = estimate(
            item,
            mode="inclusive",
            skus={"input": SKUS["input"], "output": SKUS["output"]},
            rates=rates,
        )
    assert result.complete
    assert result.known_amount_usd == Decimal(
        "0.066666666666666666666666666666666666666666666666666"
    )
