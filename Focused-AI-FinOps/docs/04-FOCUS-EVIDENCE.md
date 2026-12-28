# FOCUS evidence registry

`unified_ai_finops.focus` is an offline, versioned registry for FOCUS 1.3, 1.4
and 1.5. `get_version_evidence("1.5")` returns reviewed source links, a mapping
version and conditional mapping candidates. `assess_observation(observation,
"1.5")` reports whether the candidate source fields are present, including
reported zero, plus normalization provenance. Unknown versions fail closed.
The report identifies derived input totals. It does not produce a FOCUS row or
expose source values.

These are candidates, not validated mappings: token counts can inform
`ConsumedQuantity` only after a charge, applicable SKU, period, unit and
other conditions are established. Input totals can include cache subsets;
never add them together as independent usage. In 1.5, model identity may
inform `SkuPriceDetails.ModelId` only when matched to the identifier in
billing. Token direction and cache action describe the SKU meter, not merely
the observation. Neither is assigned by this registry.

The operational observation has no evidenced `BilledCost`, `BillingAccountId`,
`BillingCurrency`, or `ChargePeriodStart`; this list is illustrative, not the
complete set of missing requirements. A telemetry timestamp is not a charge
period, and retail estimates are not billed costs. Every report is
`operational` and `not_assessed` for conformance, regardless of field presence.
No complete schema validator, financial projection, migration, dataset-level
checks or conformance certification is implemented. A future financial feed
requires independent full version-specific and dataset-level validation.

## Evidence

Verified 2026-12-28 against the official version-tagged specifications:
[1.3](https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/tree/v1.3/specification/datasets/cost_and_usage),
[1.4](https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/tree/v1.4/specification/datasets/cost_and_usage),
[1.5](https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/tree/v1.5/specification/datasets/cost_and_usage).
Their published requirements models are linked from each registry entry. The
1.5 [SKU price details](https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/blob/v1.5/specification/datasets/cost_and_usage/columns/skupricedetails.md)
and [consumed quantity](https://github.com/FinOps-Open-Cost-and-Usage-Spec/FOCUS_Spec/blob/v1.5/specification/datasets/cost_and_usage/columns/consumedquantity.md)
requirements govern AI billing properties and cache overlap. Evidence is
curated from selected requirements, not a comprehensive schema implementation;
in particular, the 1.3 billed-cost invoice sum rule requires a match whereas
1.4 and 1.5 use a rounding variance tolerance. These rules are not evaluated.
Re-review evidence against official releases before extending the registry.
