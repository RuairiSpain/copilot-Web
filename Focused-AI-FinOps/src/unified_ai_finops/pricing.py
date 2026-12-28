"""Explicit, fail-closed retail-rate matching and unit conversion."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Literal

from .models import RetailRate, UsageObservation

Category = Literal["input", "cache_read", "cache_write", "output"]
InputMetering = Literal["inclusive", "separate_cache"]


def _calculation_context() -> Context:
    return Context(
        prec=50,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


@dataclass(frozen=True)
class EstimateLine:
    category: Category
    quantity: int | None
    amount_usd: Decimal | None
    rate_id: str | None
    status: str


@dataclass(frozen=True)
class ShowbackEstimate:
    snapshot_id: str
    lines: tuple[EstimateLine, ...]
    known_amount_usd: Decimal | None
    complete: bool


def estimate_category(
    *,
    quantity: int | None,
    model: str,
    region: str,
    sku: str,
    category: Category,
    at: datetime,
    rates: Iterable[RetailRate],
) -> tuple[Decimal | None, str]:
    if at.utcoffset() is None:
        raise ValueError("at must include a timezone")
    at = at.astimezone(UTC)
    if quantity is None:
        return None, "usage_unavailable"
    if type(quantity) is not int or quantity < 0:
        raise ValueError("quantity must be a nonnegative integer")
    validated = [
        RetailRate.model_validate({name: getattr(rate, name) for name in RetailRate.model_fields})
        for rate in rates
    ]
    matches = [
        rate
        for rate in validated
        if rate.model == model
        and rate.region == region
        and rate.sku == sku
        and rate.category == category
        and rate.effective_from.astimezone(UTC) <= at < rate.effective_to.astimezone(UTC)
    ]
    if not matches:
        return None, "rate_unavailable"
    if len(matches) != 1:
        return None, "rate_ambiguous"
    rate = matches[0]
    with localcontext(_calculation_context()):
        return Decimal(quantity) * rate.amount / Decimal(rate.tokens_per_unit), rate.rate_id


def estimate_foundry_showback(
    *,
    observation: UsageObservation,
    region: str,
    skus: Mapping[Category, str],
    input_metering: InputMetering,
    snapshot_id: str,
    rates: Iterable[RetailRate],
) -> ShowbackEstimate:
    """Estimate disjoint meters using explicit SKU and rate-snapshot evidence."""
    if observation.scope.source not in ("foundry", "otel"):
        raise ValueError("retail token estimates support Foundry and OTel observations only")
    if not snapshot_id or not region:
        raise ValueError("snapshot and region are required")
    if input_metering not in ("inclusive", "separate_cache"):
        raise ValueError("unsupported input metering")
    if any(key not in ("input", "cache_read", "cache_write", "output") for key in skus):
        raise ValueError("unsupported SKU category")
    if any(not isinstance(value, str) or not value for value in skus.values()):
        raise ValueError("SKU identifiers must be nonempty strings")
    if input_metering == "inclusive" and any(key in skus for key in ("cache_read", "cache_write")):
        raise ValueError("inclusive input cannot be combined with separate cache SKUs")

    input_quantity = observation.input_tokens
    quantities: list[tuple[Category, int | None]]
    if input_metering == "separate_cache":
        if (
            input_quantity is None
            or observation.cache_read_tokens is None
            or observation.cache_write_tokens is None
        ):
            input_quantity = None
        else:
            input_quantity -= observation.cache_read_tokens + observation.cache_write_tokens
        quantities = [
            ("input", input_quantity),
            ("cache_read", observation.cache_read_tokens),
            ("cache_write", observation.cache_write_tokens),
            ("output", observation.output_tokens),
        ]
    else:
        quantities = [("input", input_quantity), ("output", observation.output_tokens)]

    snapshot = [rate for rate in rates if rate.snapshot_id == snapshot_id]
    lines: list[EstimateLine] = []
    for category, quantity in quantities:
        if quantity is None:
            lines.append(EstimateLine(category, None, None, None, "usage_unavailable"))
        elif observation.model is None:
            lines.append(EstimateLine(category, quantity, None, None, "model_unavailable"))
        elif category not in skus:
            lines.append(EstimateLine(category, quantity, None, None, "sku_unavailable"))
        else:
            amount, result = estimate_category(
                quantity=quantity,
                model=observation.model,
                region=region,
                sku=skus[category],
                category=category,
                at=observation.observed_at,
                rates=snapshot,
            )
            lines.append(
                EstimateLine(
                    category,
                    quantity,
                    amount,
                    result if amount is not None else None,
                    "estimated" if amount is not None else result,
                )
            )
    known_amounts = [line.amount_usd for line in lines if line.amount_usd is not None]
    with localcontext(_calculation_context()):
        subtotal = sum(known_amounts, start=Decimal(0)) if known_amounts else None
    return ShowbackEstimate(
        snapshot_id=snapshot_id,
        lines=tuple(lines),
        known_amount_usd=subtotal,
        complete=all(line.status == "estimated" for line in lines),
    )
