# FND-PRV-006

## SYNOPSIS

Preview features allowed on a test or prod project

## DESCRIPTION

A Foundry project in a test or prod environment still allows preview features.

## RECOMMENDATION

Disable preview features on test and production projects once no preview dependency remains (see FND-PRV-001..005).

## EXAMPLES

```
Disable preview features on the project.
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
