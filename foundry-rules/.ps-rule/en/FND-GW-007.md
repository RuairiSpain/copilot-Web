# FND-GW-007

## SYNOPSIS

Token metric policy with too many or high-cardinality dimensions

## DESCRIPTION

llm-emit-token-metric uses more than five custom dimensions or high-cardinality combinations, which drops metrics or raises cost. FND-GW-002 already checks the five-dimension limit; this rule adds the cardinality review.

## RECOMMENDATION

Keep dimensions to low-cardinality values (subscription, API, deployment).

## EXAMPLES

```
<llm-emit-token-metric namespace="llm-metrics"><dimension name="API ID" /></llm-emit-token-metric>
```

## NOTES

- Severity dev/test/prod: warning/error/error (PSRule: Warning/Error/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- [https://learn.microsoft.com/azure/api-management/llm-emit-token-metric-policy](https://learn.microsoft.com/azure/api-management/llm-emit-token-metric-policy) (last verified 2026-12-20)
