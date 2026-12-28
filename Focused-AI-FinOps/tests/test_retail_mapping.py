from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from unified_ai_finops.models import SourceScope, UsageObservation
from unified_ai_finops.pricing import estimate_foundry_showback
from unified_ai_finops.retail_mapping import MeterBinding, bind_retail_rate

START = datetime(2026, 12, 1, tzinfo=UTC)
END = START + timedelta(days=1)
BINDING = MeterBinding(
    model="model",
    category="input",
    meter_id="meter-id",
    meter_name="meter",
    product_name="product",
    sku="sku",
    region="region",
    service_name="service",
    unit_of_measure="1M Tokens",
    tokens_per_unit=1_000_000,
    retail_effective_start=START,
    effective_from=START,
    effective_to=END,
)
ITEM = {
    "meterId": "meter-id",
    "meterName": "meter",
    "productName": "product",
    "skuName": "sku",
    "armRegionName": "region",
    "serviceName": "service",
    "unitOfMeasure": "1M Tokens",
    "currencyCode": "USD",
    "type": "Consumption",
    "effectiveStartDate": "2026-12-01T00:00:00Z",
    "tierMinimumUnits": 0,
    "retailPrice": Decimal("2.50"),
}


def bind(items=(ITEM,), *, binding=BINDING, observed_at=END):
    return bind_retail_rate(
        binding=binding,
        snapshot_id="snapshot",
        snapshot_observed_at=observed_at,
        items=items,
    )


def test_explicit_meter_can_feed_showback_without_guessing_a_sku():
    rate = bind()
    item = UsageObservation(
        scope=SourceScope(tenant_id="tenant", resource_id="resource", source="foundry"),
        native_id="id",
        observed_at=START,
        model="model",
        rule_id="test",
        rule_version="1",
        input_tokens=1_000_000,
        output_tokens=None,
    )
    estimate = estimate_foundry_showback(
        observation=item,
        region="region",
        skus={"input": "sku"},
        input_metering="inclusive",
        snapshot_id="snapshot",
        rates=[rate],
    )
    assert estimate.known_amount_usd == Decimal("2.50")
    assert estimate.lines[0].rate_id == "meter-id"
    assert not estimate.complete


@pytest.mark.parametrize(
    "items",
    [
        [],
        [ITEM, ITEM],
        [ITEM | {"unitOfMeasure": "different unit"}],
        [ITEM | {"retailPrice": 0.1}],
        [ITEM, ITEM | {"tierMinimumUnits": 1000}],
        [ITEM | {"tierMinimumUnits": None}],
        [ITEM, ITEM | {"effectiveStartDate": "2026-12-01T12:00:00Z"}],
    ],
)
def test_missing_ambiguous_tiered_or_inexact_prices_fail_closed(items):
    with pytest.raises(ValueError):
        bind(items)


def test_binding_does_not_extrapolate_beyond_observation_or_before_meter_start():
    with pytest.raises(ValueError, match="interval"):
        bind(observed_at=START)
    with pytest.raises(ValueError, match="interval"):
        bind(binding=replace(BINDING, effective_from=START - timedelta(seconds=1)))
    with pytest.raises(ValueError, match="timezone"):
        bind(binding=replace(BINDING, effective_to=datetime(2026, 12, 2)))
