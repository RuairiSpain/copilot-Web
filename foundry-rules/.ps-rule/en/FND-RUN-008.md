# FND-RUN-008

## SYNOPSIS

Deployed properties versus compiled template drift

## DESCRIPTION

Compare an allow-list of security- and availability-relevant properties of the Foundry account, project and model deployments as deployed in Azure with the values in the ARM JSON compiled from the project Bicep, and report each drifted property. Which properties count as drift is a product opinion (the allow-list below); expression-valued and service-defaulted template properties are never reported as drift.

## RECOMMENDATION

Redeploy from source control to reconcile the drift, or update the Bicep to capture the intentional change. Run azd provision --preview to see the planned change before provisioning.

## EXAMPLES

```
# Reconcile the deployed resource with the template (read-only preview first)
azd provision --preview
azd provision
```

## NOTES

- Severity dev/test/prod: info/info/warning (PSRule: Information/Information/Warning).
- Catalogue status: product-opinion. Catalogue decision: adapt.
- Evaluation class: needs-live. Status: not-evaluated.
- Not evaluated by PSRule: Deployed resource GET or what-if compared with the compiled template; the catalogue says this is a documented placeholder.
- This rule never reports Pass in PSRule. Use Foundry Doctor with live access.
- Product opinion: the behaviour is not documented as an Azure or Foundry platform fact.

## LINKS

- [https://github.com/Azure/azure-rest-api-specs/blob/main/specification/cognitiveservices/resource-manager/Microsoft.CognitiveServices/CognitiveServices/stable/2026-09-01/cognitiveservices.json](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/cognitiveservices/resource-manager/Microsoft.CognitiveServices/CognitiveServices/stable/2026-09-01/cognitiveservices.json) (last verified 2026-10-19)
- [https://github.com/Azure/azure-rest-api-specs/blob/main/specification/resources/resource-manager/Microsoft.Resources/deployments/stable/2025-04-01/deployments.json](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/resources/resource-manager/Microsoft.Resources/deployments/stable/2025-04-01/deployments.json) (last verified 2026-10-04)
- [https://github.com/Azure/azure-dev/blob/main/cli/azd/docs/extensions/extension-framework.md](https://github.com/Azure/azure-dev/blob/main/cli/azd/docs/extensions/extension-framework.md) (last verified 2026-10-04)
