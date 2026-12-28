# FND-IQ-015

## SYNOPSIS

text-embedding-3 without dimension truncation

## DESCRIPTION

A text-embedding-3 model is used at full dimensions where storage matters; MRL truncation can reduce dimensions with little quality loss.

## RECOMMENDATION

See the description; record the decision in the index definition.

## EXAMPLES

```
Update the index, skillset or knowledge base definition.
```

## NOTES

- Severity dev/test/prod: info/info/info (PSRule: Information/Information/Information).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
