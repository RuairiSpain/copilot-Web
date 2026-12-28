# FND-LCM-008

## SYNOPSIS

Deployment on a Legacy or Deprecated model

## DESCRIPTION

A deployment uses a model whose lifecycle status is Legacy or Deprecated.

## RECOMMENDATION

Move to a supported model.

## EXAMPLES

```
Upgrade the deployment.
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
