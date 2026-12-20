# FND-LCM-003

## SYNOPSIS

Provisioned deployment without a replacement plan

## DESCRIPTION

A provisioned-throughput deployment has no recorded replacement model in .foundry-doctor/lifecycle.yaml. Reservations are tied to a model and need planning before retirement.

## RECOMMENDATION

Record the replacement model and switch date for each provisioned deployment.

## EXAMPLES

```
models:
  - deployment: chat-ptu
    replacement: gpt-5-mini
```

## NOTES

- Severity dev/test/prod: info/warning/error (PSRule: Information/Warning/Error).
- Catalogue status: product-opinion. Catalogue decision: native.
- Evaluation class: needs-input. Status: not-evaluated.
- Not evaluated by PSRule: Suite rule added after the v1 export decisions; it reads repository files that PSRule does not receive.
- How to feed it: None implemented. Use Foundry Doctor.
- This rule never reports Pass in PSRule.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- [https://learn.microsoft.com/azure/foundry/foundry-models/concepts/deployment-types](https://learn.microsoft.com/azure/foundry/foundry-models/concepts/deployment-types) (last verified 2026-12-20)
- [https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments](https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments) (last verified 2026-12-20)
