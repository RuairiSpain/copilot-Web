# FND-LCM-004

## SYNOPSIS

Preview model version in production

## DESCRIPTION

A model deployment uses a preview model version in a production environment. Preview models can change or retire at short notice.

## RECOMMENDATION

Deploy a GA model version in production.

## EXAMPLES

```
model: {name: gpt-4.1, version: '2025-04-14'}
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

- [https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments](https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments) (last verified 2026-12-20)
