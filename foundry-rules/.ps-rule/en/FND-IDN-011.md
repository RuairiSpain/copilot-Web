# FND-IDN-011

## SYNOPSIS

OpenAPI tool configured for OAuth identity passthrough

## DESCRIPTION

An OpenAPI tool is configured for OAuth identity passthrough, which is not supported.

## RECOMMENDATION

Use a supported authentication mode for OpenAPI tools.

## EXAMPLES

```
Use a project connection.
```

## NOTES

- Severity dev/test/prod: warning/error/error (PSRule: Warning/Error/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it needs live Azure reads and is evaluated only by Foundry Doctor.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- No source recorded yet; the rule ships at info until its facts are verified.
