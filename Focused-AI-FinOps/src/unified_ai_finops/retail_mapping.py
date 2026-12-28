"""Bind explicitly reviewed retail meters to showback rates without SKU guessing."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from .models import RetailRate
from .pricing import Category


@dataclass(frozen=True)
class MeterBinding:
    model: str
    category: Category
    meter_id: str
    meter_name: str
    product_name: str
    sku: str
    region: str
    service_name: str
    unit_of_measure: str
    tokens_per_unit: int
    retail_effective_start: datetime
    effective_from: datetime
    effective_to: datetime


def _utc(value: datetime, field: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return value.astimezone(UTC)


def bind_retail_rate(
    *,
    binding: MeterBinding,
    snapshot_id: str,
    snapshot_observed_at: datetime,
    items: Sequence[Mapping[str, object]],
) -> RetailRate:
    """Bind one unique, explicit USD consumption meter to a reviewed interval.

    The caller must independently verify model-to-meter semantics, token-unit
    conversion, snapshot completeness, interval applicability and approval.
    No retail record proves an Azure invoice or a contractual price.
    """
    strings = (
        binding.model,
        binding.meter_id,
        binding.meter_name,
        binding.product_name,
        binding.sku,
        binding.region,
        binding.service_name,
        binding.unit_of_measure,
        snapshot_id,
    )
    if any(not isinstance(value, str) or not value.strip() for value in strings):
        raise ValueError("meter and snapshot identifiers must be nonempty")
    if binding.category not in ("input", "cache_read", "cache_write", "output"):
        raise ValueError("unsupported token category")
    if type(binding.tokens_per_unit) is not int or binding.tokens_per_unit <= 0:
        raise ValueError("tokens_per_unit must be a positive integer")
    retail_start = _utc(binding.retail_effective_start, "retail_effective_start")
    start = _utc(binding.effective_from, "effective_from")
    end = _utc(binding.effective_to, "effective_to")
    observed_at = _utc(snapshot_observed_at, "snapshot_observed_at")
    if not retail_start <= start < end <= observed_at:
        raise ValueError("binding interval must lie within the observed snapshot period")

    matches = []
    for item in items:
        if not isinstance(item, Mapping):
            raise TypeError("retail snapshot contains an invalid item")
        if any(
            item.get(key) != value
            for key, value in (
                ("meterId", binding.meter_id),
                ("meterName", binding.meter_name),
                ("productName", binding.product_name),
                ("skuName", binding.sku),
                ("armRegionName", binding.region),
                ("serviceName", binding.service_name),
                ("unitOfMeasure", binding.unit_of_measure),
                ("currencyCode", "USD"),
                ("type", "Consumption"),
            )
        ):
            continue
        raw_start = item.get("effectiveStartDate")
        if not isinstance(raw_start, str):
            raise TypeError("matching retail meter has an invalid effective start")
        try:
            item_start = _utc(datetime.fromisoformat(raw_start), "effectiveStartDate")
        except ValueError:
            raise ValueError("matching retail meter has an invalid effective start") from None
        tier = item.get("tierMinimumUnits")
        if type(tier) not in (int, Decimal) or not Decimal(tier).is_finite() or tier != 0:
            raise ValueError("tiered or unknown retail prices are unsupported")
        if retail_start < item_start < end:
            raise ValueError("a later retail price overlaps the binding interval")
        if item_start != retail_start:
            continue
        matches.append(item)
    if len(matches) != 1:
        raise ValueError("retail meter selection must match exactly one untiered price")
    amount = matches[0].get("retailPrice")
    if type(amount) not in (int, Decimal) or not Decimal(amount).is_finite() or amount < 0:
        raise ValueError("retail price must be an exact nonnegative number")
    return RetailRate(
        rate_id=binding.meter_id,
        model=binding.model,
        region=binding.region,
        sku=binding.sku,
        category=binding.category,
        currency="USD",
        amount=Decimal(amount),
        tokens_per_unit=binding.tokens_per_unit,
        effective_from=start,
        effective_to=end,
        snapshot_id=snapshot_id,
    )
