# FND-GW-008

## SYNOPSIS

Email or UPN used as a metric dimension

## DESCRIPTION

A gateway metric dimension carries an email address or user principal name. Metrics are not a store for personal data and high-cardinality dimensions are dropped.

## RECOMMENDATION

Use a salted hash of the user ID in logs instead of metric dimensions (FinOps per-user cost uses logs, Suite PRD I-08).

## EXAMPLES

```
<dimension name="User" value="@(context.User.Id)" />  <!-- not email or UPN -->
```

## NOTES

- Severity dev/test/prod: error/error/error (PSRule: Error/Error/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- [https://learn.microsoft.com/azure/api-management/llm-emit-token-metric-policy](https://learn.microsoft.com/azure/api-management/llm-emit-token-metric-policy) (last verified 2026-12-20)
