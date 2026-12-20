# FND-LCM-007

## SYNOPSIS

Deployed model version retiring soon

## DESCRIPTION

A deployed model version retires within 90 days (warning) or 30 days (error).

## RECOMMENDATION

Plan and test the replacement before the retirement date.

## EXAMPLES

```
Upgrade the deployment to the replacement version after evaluation.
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
