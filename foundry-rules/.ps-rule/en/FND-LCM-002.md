# FND-LCM-002

## SYNOPSIS

Pinned deployment without an upgrade runbook

## DESCRIPTION

A model deployment sets versionUpgradeOption NoAutoUpgrade and the repository has no model-upgrade runbook, so the retirement date arrives without a plan.

## RECOMMENDATION

Write a model-upgrade runbook: evaluation set, owner, replacement version and date.

## EXAMPLES

```
docs/runbooks/model-upgrade.md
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

- [https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments](https://learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts/deployments) (last verified 2026-12-20)
