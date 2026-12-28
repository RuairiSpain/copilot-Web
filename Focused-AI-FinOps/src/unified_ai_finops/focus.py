"""Versioned FOCUS mapping evidence, not a financial projection or validator."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from .models import UsageObservation


@dataclass(frozen=True)
class MappingCandidate:
    source_field: str
    target: str
    condition: str


@dataclass(frozen=True)
class VersionEvidence:
    version: str
    mapping_version: str
    specification_url: str
    requirements_model_url: str
    verified_on: str
    candidates: tuple[MappingCandidate, ...]
    unavailable_billing_fields: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class CandidateEvidence:
    candidate: MappingCandidate
    source_value_present: bool


@dataclass(frozen=True)
class ObservationEvidence:
    version: VersionEvidence
    classification: Literal["operational"]
    conformance: Literal["not_assessed"]
    source: str
    source_schema_version: str | None
    normalization_rule_id: str
    normalization_rule_version: str
    input_derived: bool
    candidates: tuple[CandidateEvidence, ...]


_RELEASE = "https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/releases/download"
_GAPS = ("BilledCost", "BillingAccountId", "BillingCurrency", "ChargePeriodStart")
_QUANTITY_CONDITION = (
    "Requires an evidenced matching usage charge, SKU, unit, period and applicable "
    "FOCUS nullability rules; telemetry totals may overlap cache or other subsets."
)
_QUANTITIES = (
    MappingCandidate("input_tokens", "ConsumedQuantity", _QUANTITY_CONDITION),
    MappingCandidate("output_tokens", "ConsumedQuantity", _QUANTITY_CONDITION),
    MappingCandidate("cache_read_tokens", "ConsumedQuantity", _QUANTITY_CONDITION),
    MappingCandidate("cache_write_tokens", "ConsumedQuantity", _QUANTITY_CONDITION),
)


def _version(version: str, model: str, *, ai_model: bool = False) -> VersionEvidence:
    candidates = _QUANTITIES
    if ai_model:
        candidates += (
            MappingCandidate(
                "model",
                "SkuPriceDetails.ModelId",
                "Only if billing evidence establishes that this is the model ID as billed.",
            ),
        )
    return VersionEvidence(
        version=version,
        mapping_version="1",
        specification_url=(
            "https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/"
            f"tree/v{version}/specification/datasets/cost_and_usage"
        ),
        requirements_model_url=f"{_RELEASE}/v{version}/{model}",
        verified_on="2026-12-28",
        candidates=candidates,
        unavailable_billing_fields=_GAPS,
        note=(
            "1.5 SKU price details can describe billed model and token direction/cache "
            "action; those properties depend on the SKU meter, not telemetry alone. "
            "Token quantities counted in separate cache rows must not be double counted."
            if ai_model
            else (
                "The 1.3 billed-cost invoice-sum rule requires a match; "
                "no AI-specific SKU property mapping is asserted here."
                if version == "1.3"
                else "The 1.4 billed-cost invoice-sum rule uses a rounding variance tolerance; "
                "no AI-specific SKU property mapping is asserted here."
            )
        ),
    )


_VERSIONS = MappingProxyType(
    {
        "1.3": _version("1.3", "model-1.3.0.1.json"),
        "1.4": _version("1.4", "model-1.4.0.1.json"),
        "1.5": _version("1.5", "model-1.5.json", ai_model=True),
    }
)


def get_version_evidence(version: str) -> VersionEvidence:
    """Return a reviewed registry entry; unknown versions fail closed."""
    try:
        return _VERSIONS[version]
    except KeyError:
        raise ValueError(f"unsupported FOCUS version: {version!r}") from None


def assess_observation(observation: UsageObservation, version: str) -> ObservationEvidence:
    """Report source-field presence, not applicability, values, or conformance."""
    entry = get_version_evidence(version)
    return ObservationEvidence(
        version=entry,
        classification="operational",
        conformance="not_assessed",
        source=observation.scope.source,
        source_schema_version=observation.source_schema_version,
        normalization_rule_id=observation.rule_id,
        normalization_rule_version=observation.rule_version,
        input_derived=observation.derived_input,
        candidates=tuple(
            CandidateEvidence(candidate, getattr(observation, candidate.source_field) is not None)
            for candidate in entry.candidates
        ),
    )
