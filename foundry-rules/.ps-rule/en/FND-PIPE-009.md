# FND-PIPE-009

## SYNOPSIS

Prod agent version created outside the pipeline

## DESCRIPTION

An agent version in production was created outside the delivery pipeline (portal or ad-hoc script).

## RECOMMENDATION

Create production versions only from the pipeline.

## EXAMPLES

```
Restrict write access in production.
```

## NOTES

- Severity dev/test/prod: info/warning/error (PSRule: Information/Warning/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
