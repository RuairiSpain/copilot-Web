# FND-AGT-013

## SYNOPSIS

Connectors with broad scopes or shared service accounts

## DESCRIPTION

Connectors use broad OAuth scopes or a shared service account, so every user acts with the same wide access.

## RECOMMENDATION

Use per-user OAuth with least-privilege scopes.

## EXAMPLES

```
Narrow the connector scopes.
```

## NOTES

- Severity dev/test/prod: warning/warning/error (PSRule: Warning/Warning/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
