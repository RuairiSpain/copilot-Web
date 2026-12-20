# FND-GW-011

## SYNOPSIS

Semantic cache without a vector-capable Redis

## DESCRIPTION

A semantic cache policy is configured without a Redis backend that supports vector search.

## RECOMMENDATION

Use a Redis backend with vector search for semantic caching.

## EXAMPLES

```
Configure the external cache.
```

## NOTES

- Severity dev/test/prod: info/info/info (PSRule: Information/Information/Information).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
