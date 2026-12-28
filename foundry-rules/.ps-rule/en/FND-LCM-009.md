# FND-LCM-009

## SYNOPSIS

Replacement model available but not evaluated

## DESCRIPTION

A replacement model is available in the region and no evaluation in the last 30 days references it.

## RECOMMENDATION

Evaluate the replacement model against your regression set.

## EXAMPLES

```
Run the regression evaluation on the replacement.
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
