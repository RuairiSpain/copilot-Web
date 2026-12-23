# CORA MLOps Bicep scaffold

This is a **design scaffold, not a production-ready deployment**. Nothing has been deployed. It models the preferred four-resource-group option in the current subscription; it does not create or modify the existing Entra tenant or Fabric workspace.

## What it contains

`main.bicep` declares four workload resource groups and five separate user-assigned identities: AML workspace, training, STAGE, PROD, and publisher. The optional modules create:

- A DEV AML workspace using explicitly supplied existing Storage, Key Vault, Container Registry, and Application Insights resource IDs. Public workspace access is disabled and the managed network is set to `AllowOnlyApprovedOutbound`.
- Separate Linux Elastic Premium plans and Function Apps for STAGE and PROD, using supplied integration subnet, host storage and content-share references. Both apps are **disabled**, including when their deployment flags are true. This is not a production activation mechanism.

`deployAml`, `deployStage`, and `deployProd` default to `false`. A foundation deployment still creates resource groups and identities and can modify tags on existing resource groups. Optional plans can incur costs even while apps are disabled. The sample uses illustrative placeholders and is not a deployable environment configuration.

The scaffold is inspired by the separation and isolation patterns in [Azure MLOps v2](https://github.com/Azure/mlops-v2) and the [Azure Machine Learning managed network guidance](https://learn.microsoft.com/azure/machine-learning/how-to-managed-network); it does not import, vendor, or claim conformance with either. Select and pin any accelerator components separately.

## Missing controls and prerequisites

This template does **not** create private endpoints or private DNS, VNets, routing/firewall rules, AML outbound rules/compute, storage accounts, registries, Key Vault, App Insights for the Functions, diagnostics, alerts, RBAC assignments, federated identities, Fabric transfers/publication, pipelines, application code, or approval gates. It does not configure backup, recovery or availability settings. AML and Functions are inaccessible or nonfunctional until their dependencies, permissions, and connectivity are provisioned and tested separately. Public access being disabled is not proof of working private access.

The four RG names, five identity names, Stage/Prod subnet IDs, host accounts, content shares and secret references must be distinct as appropriate to the approved isolation model. The template **does not enforce** cross-environment distinctness or validate the actual tenant, roles, subnet delegation, private DNS or network reachability. Verify these manually and with policy before deploying. Three-RG deployments are not implemented. Resource IDs must refer to resources in approved scopes and the current subscription unless cross-subscription usage is explicitly supported and approved.

The Functions module assumes standard Azure public-cloud DNS for `AzureWebJobsStorage__accountName` and requires the identity-based host-storage data roles appropriate for the deployed triggers and extensions. Configure private endpoints/DNS for all required storage services and, if private app access or deployment is needed, the relevant app/SCM endpoints. Pre-create the private Azure Files content share. Because the connection is a Key Vault reference, the module sets `WEBSITE_SKIP_CONTENTSHARE_VALIDATION=1`: deployment will not verify or create the share. Independently validate the share, secret and connectivity before trying to start an app.

### Premium content-share decision

The draft excludes shared-account key flows, but [Microsoft documents](https://learn.microsoft.com/azure/azure-functions/manage-connections) that Azure Files content shares for dynamic scaling on Elastic Premium do not currently support managed identity. This scaffold therefore requires a **URI to an already existing Key Vault secret** for the content-share connection string; it neither creates nor outputs the secret or account key. The app identity needs approved secret access and private Key Vault connectivity. This is an explicit **unapproved exception**, not compliance with the no-shared-key requirement. Do not deploy the Function modules until security approves this design or the hosting/content approach is redesigned and validated. Never put the secret value in the parameter file.

## Inputs and sequence

1. Complete D1–D6 and the relevant security and design gates in the [readiness review](../README.md). Confirm Azure region, quotas, naming, policies, permissions, cost and approved resource ownership. Select accelerator versions if any are adopted.
2. Copy `main.example.bicepparam` locally, retain its relative `using './main.bicep'` path, and replace **every** placeholder, including the illustrative `EP1` SKUs. Keep actual credentials out of the file. The file is for one subscription and four distinct RGs; the scaffold does not deploy Fabric resources.
3. Use Bicep CLI to compile without contacting Azure:

   ```sh
   bicep build Cora-MLOps/infra/main.bicep --stdout > /dev/null
   bicep build-params Cora-MLOps/infra/main.example.bicepparam --stdout > /dev/null
   PYTHONDONTWRITEBYTECODE=1 BICEP_BIN=bicep python3 -m unittest discover -s Cora-MLOps/infra/tests -v
   ```

4. After authorization and with Azure CLI signed into the **intended subscription**, review a subscription-scoped what-if using a completed parameter file:

   ```sh
   az deployment sub what-if --location <deployment-metadata-region> \
     --template-file Cora-MLOps/infra/main.bicep \
     --parameters Cora-MLOps/infra/<local-parameters>.bicepparam
   ```

   What-if requires Azure permissions and can be incomplete. It is not proof of runtime access or policy compliance. Do not run a deployment against the example placeholders.
5. If approved, first deploy the foundation with all three flags `false` using `az deployment sub create` with the same location/template/parameter arguments. Its outputs include identity resource IDs and principal IDs. The platform team must then create and verify the prerequisite RBAC, network, DNS, approved dependencies and content-share secret. Workspace identity permissions must exist **before** creating the AML workspace; the training identity is not yet attached to compute.
6. Only after approvals, test and enable individual deployment flags for a subsequent what-if and deployment. The Function Apps remain disabled. Their startup, package deployment, private networking, storage/Key Vault access, and telemetry require implementation and verification before any activation. Production additionally requires G0–G3 and the draft's release-blocking conditions.

Deployment permissions include subscription-scope resource-group writes and workload-RG deployments; separate principals may be needed for network changes and role assignments. Use least privilege, approved PIM and federated CI/CD. Do not assume Bicep deployment alone grants permissions on referenced resources.
