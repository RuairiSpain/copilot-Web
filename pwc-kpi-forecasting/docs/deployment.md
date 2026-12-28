# Deploy the solution

Nothing here has been deployed. The templates compile, the images run offline and the job
definitions were checked against the Azure ML SDK. See [what is unverified](#not-verified-yet).

You need an existing Fabric capacity and one empty workspace for each environment. This guide
creates everything else. How the running system behaves is in [operations.md](operations.md).

## What is created

| Resource group | Contents |
|---|---|
| `rg-kpi-<env>` | Azure ML workspace `mlw-kpi-<env>` (clusters `trainer`, `scorer`), lake, archive, container registry, network, private DNS, logs, alerts, key vaults, email service, dashboards, optional language model |
| `rg-kpi-<env>-evaluator` | Second workspace `mlw-kpi-<env>-eval` (cluster `evaluator`) and the storage for the workbook and holdout truth |
| `rg-kpi-<env>-identity` | All managed identities and the GitHub trust. The deployment identity has no access here |
| Fabric workspace | Lakehouse, SQL database, settings, notebooks and four pipelines |
| `rg-kpi-release` | One private, immutable store that carries approved models from Stage to Prod |

- Data services refuse public access, shared keys and anonymous access. Clusters have no
  public IP and no local login, and scale to zero.
- Azure ML's managed network allows only approved private endpoints and the required Azure
  services. There are no internet (FQDN) rules.
- GitHub calls only Azure Resource Manager. It never reads data, so runners need no private
  network. Jobs run from a prebuilt image that contains the code, settings and quality gates.
- Stage and Prod encrypt storage with a customer-managed key. The registry uses
  Microsoft-managed keys because it holds only code images.
- The training workspace has no role on evaluator storage and no network path to it.

## 1. Prepare GitHub

**Use a private repository for Stage and Prod.** Workflow logs in a public repository are
public. The workflows print only names and states, but logs still show activity and model
versions.

Create twelve environments: `<env>`, `<env>-infra`, `<env>-evaluator` and `<env>-fabric` for
`dev`, `stage` and `prod`. For every Stage and Prod environment add required reviewers, prevent
self-review and allow only the `main` branch. Protect `main` and require review of `infra/`,
`config/` and `.github/`. Required reviewers on private repositories need a suitable GitHub plan.

```bash
repo=<owner>/<name>
for env in dev stage prod; do for suffix in "" -infra -evaluator -fabric; do
  echo '{"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}' |
    gh api -X PUT "repos/$repo/environments/$env$suffix" --input -
  gh api -X POST "repos/$repo/environments/$env$suffix/deployment-branch-policies" -f name=main
done; done
```

Add the reviewers in *Settings > Environments*.

## 2. Bootstrap (administrator, once per environment)

Needs Owner on the subscription. Use a separate subscription for each environment if you can.

```bash
az deployment sub create --name kpi-bootstrap-dev --location westeurope \
  --template-file infra/bootstrap.bicep \
  --parameters environmentName=dev location=westeurope githubRepository="$repo"
az deployment sub show --name kpi-bootstrap-dev --query properties.outputs
```

The output has one client ID for each GitHub environment. In each environment set the secrets
`AZURE_CLIENT_ID` (its own value), `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`
(`<env>-fabric` needs no subscription). These are identifiers, not passwords: they are
secrets only so that GitHub hides them in logs.

If the repository customises its OIDC subject, set `oidcSubjectPrefix` as well.

## 3. Settings for each `<env>-infra` environment

| Name | Kind | Purpose |
|---|---|---|
| `KPI_LOCATION` | variable, required | Azure region |
| `KPI_ALERT_EMAILS` | secret, required | Comma-separated alert addresses |
| `KPI_FABRIC_WORKSPACE_ID` | secret | Lets this Fabric workspace reach the lake |
| `KPI_FABRIC_PRINCIPAL_ID` | secret | Object ID of the Fabric workspace identity |
| `KPI_OPERATOR_PREFIXES`, `KPI_EVALUATOR_PREFIXES` | secret | Address ranges allowed to reach the private endpoints; empty means nobody |
| `KPI_ADDRESS_PREFIX` | secret | Network range, a `/24`; must not overlap the hub |
| `KPI_HUB_VNET_ID`, `KPI_DNS_ZONE_RESOURCE_GROUP_ID` | secret | Optional hub peering and central private DNS |
| `KPI_MONTHLY_BUDGET`, `KPI_BUDGET_START_DATE` | variable | Optional cost alert; the date is the first of a month |
| `KPI_LOCK_ARCHIVE` | variable | `true` locks retention. **This cannot be undone** |
| `KPI_RELEASE_STORAGE_ID` | secret, Stage and Prod | Added in step 5 |
| `KPI_NOTEBOOK_APP_PRINCIPAL_ID` | secret | From step 6. Creates the email service and the certificate vault |
| `KPI_EMAIL_DATA_LOCATION` | variable | Where email data is kept, for example `Europe` (default) or `UK` |
| `KPI_EMAIL_DOMAIN`, `KPI_EMAIL_DOMAIN_VERIFIED` | secret, variable | Your sender domain. **Required for Prod**: the Microsoft test domain has very low limits |
| `KPI_LLM_MODEL_NAME`, `KPI_LLM_MODEL_VERSION` | variable | Optional model for the email introduction; it must be offered in your region |
| `KPI_FABRIC_SCHEDULED` | variable | `true` once the schedule runs; turns on the alert for a silent Fabric |
| `KPI_PORTAL_...`, `KPI_FABRIC_SQL_...` | see step 8 | Create the dashboards |

## 4. Deploy

Run the *PwC KPI infrastructure* workflow with `what-if`, review it, then run `deploy`. The
first deployment can fail while new role assignments take effect; run it again.

Read the outputs with the command that the workflow prints. Then:

- Set the variable `KPI_REGISTRY_NAME` in `<env>` and `<env>-evaluator` to
  `AZURE_CONTAINER_REGISTRY_NAME`.
- Copy the other `settings` values into `config/environments/<env>.yaml` through a pull
  request, or into `PWC_<ENV>_...` variables.

People get no access from the templates, and the deployment identity can only grant roles to
service identities. An administrator grants these to Entra groups, preferably through PIM:

| Group | Role | Scope |
|---|---|---|
| Evaluators | Storage Blob Data Contributor | Container `intake` |
| Evaluators | Storage Blob Data Reader | Container `truth` |
| Operators | Reader, and AzureML Data Scientist only where they must act by hand | `rg-kpi-<env>` |

Never put one person in both groups for Stage or Prod.

## 5. Release store (Stage and Prod)

1. Deploy Stage and Prod.
2. In `prod-infra` add `KPI_STAGE_TRAINER_PRINCIPAL_ID`, `KPI_STAGE_WORKSPACE_PRINCIPAL_ID`,
   `KPI_PROD_TRAINER_PRINCIPAL_ID` and `KPI_PROD_WORKSPACE_PRINCIPAL_ID` from the
   `releaseAccess` outputs.
3. Run the infrastructure workflow with the target `release-store`.
4. Set `KPI_RELEASE_STORAGE_ID` in `stage-infra` and `prod-infra`, then deploy both again.

If Stage and Prod use different subscriptions, a Stage administrator may need to accept the
private endpoint connection.

## 6. Email and the notebook identity (administrator)

The notebooks sign in to email, SQL, Azure ML and the language model as one Entra application.
Its certificate lives in a private vault that only the Fabric workspace identity can read, so
somebody who runs a notebook by hand gets no access to those services.

```bash
env=dev
app=$(az ad app create --display-name "kpi-notebooks-$env" --query appId -o tsv)
az ad sp create --id "$app" --query id -o tsv   # KPI_NOTEBOOK_APP_PRINCIPAL_ID
```

1. Set that secret and `KPI_FABRIC_PRINCIPAL_ID` in `<env>-infra`, then deploy again.
2. For your own sender domain, publish the DNS records from the output `emailDomainRecords`, verify
   the domain in the Azure portal (*Email Communication Services > Provision domains*), set
   `KPI_EMAIL_DOMAIN_VERIFIED` to `true` and deploy again.
3. From a machine that reaches the private network, with *Key Vault Certificates Officer* on the
   vault `kv-kpi-<env>-nb-...`:

```bash
az keyvault certificate contact add --vault-name "$vault" --email <team mailbox>
az keyvault certificate create --vault-name "$vault" --name kpi-notebooks \
  --policy @infra/notebook-certificate.json
az ad app credential reset --id "$app" --keyvault "$vault" --cert kpi-notebooks --append
```

**The certificate does not renew itself**, because Entra ID would not know the new key. The team
mailbox gets a reminder 45 days before it expires. Then repeat the last two commands, check one
delivery and remove the old key from the application. An expired certificate stops all emails.

## 7. Fabric

1. Enable the *workspace identity*. Its object ID is `KPI_FABRIC_PRINCIPAL_ID`.
2. In the Fabric admin settings allow service principals to use Fabric APIs, for a security group
   with the `github-fabric` identity (bootstrap output `fabricDeployerPrincipalId`). Give that
   identity the *Contributor* role in the workspace. It can then also read the workspace.
3. Create a Fabric connection that runs notebooks as the workspace identity, and share it with the
   deployment identity. Its ID is `FABRIC_NOTEBOOK_CONNECTION_ID`.
4. Copy `.env.<env>.example`, fill it in and store the whole text as the secret `KPI_SETTINGS` in
   `<env>-fabric`. Most values are in the `settings` output of step 4. Approvals are not in this
   file: they are changed only in `config/environments/<env>.yaml`.
5. Run the *PwC KPI Fabric items* workflow with `check`, then `deploy`. It creates the lakehouse,
   the SQL database with its tables and roles, the settings, notebooks and pipelines.
6. Add your two source tables to `KpiLakehouse`, for example as OneLake shortcuts
   ([contract](operations.md#source-data)), and the shortcuts `Files/snapshots` and
   `Files/forecasts` to the lake containers. Trusted workspace access needs an F capacity.
7. Add managed private endpoints from the workspace to the certificate vault and the language
   model, and approve them in Azure.
8. Share the item `KpiOperations` with the notebook application and the portal identity, with
   *Read* only. **Do not give them a workspace role**: that would show them all data.
9. Set `FABRIC_LAKEHOUSE_ID` and `FABRIC_PIPELINE_ID` (`KpiWeekly`), deploy again and run
   `KpiWeekly` once by hand. It needs a registered scoring component and model from step 9.
10. When everything works and is approved, set `FABRIC_SCHEDULE_ENABLED=true`, deploy again, and
    set `KPI_FABRIC_SCHEDULED` to `true`. Deployment refuses a schedule while an approval is missing.

The names above stand for `PWC_<ENV>_FABRIC_...` in `KPI_SETTINGS`.

## 8. Dashboards

Create the application that people sign in to. It holds no secret: App Service proves itself with
its managed identity. Save this as `roles.json`:

```json
[
  {"allowedMemberTypes": ["User"], "displayName": "KPI operator", "description": "Manage failed emails",
   "id": "6c1c1c0e-0a57-4d0e-9a55-3f1f6a2f7b01", "isEnabled": true, "value": "Kpi.Operator"},
  {"allowedMemberTypes": ["User"], "displayName": "KPI access administrator", "description": "Decide who sees what",
   "id": "6c1c1c0e-0a57-4d0e-9a55-3f1f6a2f7b02", "isEnabled": true, "value": "Kpi.AccessAdmin"}
]
```

And this as `credential.json`, with your tenant ID and the bootstrap output `portalPrincipalId`:

```json
{
  "name": "app-service",
  "issuer": "https://login.microsoftonline.com/<tenant ID>/v2.0",
  "subject": "<portalPrincipalId>",
  "audiences": ["api://AzureADTokenExchange"]
}
```

```bash
host=app-kpi-dev-<suffix>.azurewebsites.net   # the suffix that ends the lake storage account name
app=$(az ad app create --display-name "kpi-portal-$env" --sign-in-audience AzureADMyOrg \
  --web-redirect-uris "https://$host/.auth/login/aad/callback" --enable-id-token-issuance true \
  --app-roles @roles.json --query appId -o tsv)
sp=$(az ad sp create --id "$app" --query id -o tsv)
az ad sp update --id "$sp" --set appRoleAssignmentRequired=true
az ad app federated-credential create --id "$app" --parameters @credential.json
```

1. Assign the user group and the two roles in *Enterprise applications > kpi-portal-<env>*.
   Appoint at least **two access administrators**: nobody can give access to themselves.
2. Build the image with *PwC KPI images*: image `portal`, environment `dev`. Import the same digest
   into Stage and then Prod.
3. Set these in `<env>-infra` and deploy. The web app exists only when all but the prefixes are set:

| Name | Kind | Value |
|---|---|---|
| `KPI_PORTAL_SIGN_IN_CLIENT_ID` | secret | `$app` |
| `KPI_PORTAL_IMAGE_DIGEST` | variable | 64 hex digits from the image workflow |
| `KPI_PORTAL_USER_DOMAINS` | secret | Comma-separated email domains that may get notifications |
| `KPI_PORTAL_PREFIXES` | secret | Networks of the users, for example the VPN range; empty means nobody |
| `KPI_FABRIC_SQL_SERVER`, `KPI_FABRIC_SQL_DATABASE` | secret | From *Settings > Connection strings* of `KpiOperations` |

4. Set the secret `KPI_PORTAL_IDENTITY_CLIENT_ID` in `<env>-fabric` (bootstrap output
   `portalClientId`) and `NOTIFICATIONS_DASHBOARD_BASE_URL` in `KPI_SETTINGS`, then deploy Fabric
   again. The portal gets its database role, and emails link to the portal.

The portal is private. Users need the VPN or a peered network, and private DNS. With central DNS
zones the hub also needs `privatelink.azurewebsites.net`.

## 9. Train and release a model

| Step | Workflow | Notes |
|---|---|---|
| Build the image | *images*, `steps`, `dev`, no digest | Note the digest. Import the same digest into Stage and then Prod |
| Load data | *evaluator*, `intake` | For approved data, an evaluator first uploads one workbook to `intake/<dataset version>/` over the private network. Synthetic data is generated in the job; Prod refuses it |
| Compare strategies | *model operations*, `compare`, cutoff `2025-05-01` | Optional. See [choose a strategy](automl-and-reconciliation.md#choose-a-strategy) |
| Train a candidate | *model operations*, `train`, cutoff `2025-05-01` | Forecasts FY2026 and compares it with both baselines for 24 KPI and level combinations |
| Refit | `train`, cutoff `2026-11-01`, `approved_version` | Uses the approved candidate's configuration on all closed months |
| Holdout | *evaluator*, `holdout` | Once, after the approach is frozen. The report is in the `truth` container |
| Release | `export-release` in Stage, `import-release` in Prod | Give the bundle digest from the refit log. Any changed file stops the copy |
| Enable scoring | `register-scoring` | Creates a pinned scoring component |
| Activate | *Fabric items*, `deploy` | First change `FABRIC_SCORING_COMPONENT_VERSION` and `FABRIC_SCORING_MODEL_VERSION` in `KPI_SETTINGS` |
| Roll back | *Fabric items*, `deploy` | Restore the previous two versions. Old models and components are kept |

`governance.acceptance_tolerance` and `governance.bias_limits` are empty. **Stage and Prod
training fails until the business sets them in the YAML.** Dev only reports these gates.
Coverage and reconciliation must pass everywhere.
Comparison and training definitions carry a fingerprint of the checkout's forecasting settings;
the steps image must contain the same settings. Evaluation fails if an otherwise measurable
observation has no seasonal-naive baseline, rather than silently excluding it from the gates.
Full-year projections and variances are undefined when required year-to-date actual months
are missing; weighted KPIs also require the actual months of their underlying weights.

The dataset is not cut into a fixed FY2025 validation file. AutoML validates with rolling
origins before the cutoff, so FY2025 is used to select the model and FY2026 stays unseen.

A GitHub job stops waiting after 45 minutes, but the Azure job continues; check it in Azure ML before you start another.

## Known limits

- **The infrastructure identity is powerful.** It can grant data roles inside its own resource
  groups, although not administrator or identity roles. Protect `<env>-infra` accordingly.
- **Treat Fabric workspace editors as administrators.** They can read the forecasts, change the
  settings, and change a notebook that a pipeline then runs with the notebook application. That
  application can submit any job in the training workspace, but not in the evaluator workspace.
- **Email leaves the private network.** Communication Services has no private endpoint. Access keys
  are off and only the notebook application can send. Its custom role must include `Write` on the
  email resources, because Azure requires it for sending. Email logs contain recipient addresses.
- App Service logs contain the names of the organisation units that people open.
- Fabric public libraries are pinned by version, but Fabric cannot check their hashes.
- Snapshots in the lake are not deleted automatically. Retention covers the Fabric tables.
- The trainer and scorer can both write to `forecasts`. The archive copy is immutable.
- Microsoft's HTS components are not used: this project's own code splits and sums the forecasts.
- Continuous costs come mainly from the Premium registry, private endpoints and logs. Training
  cost depends on `config/forecasting.yaml` and the cluster size.
- Recovery in another region is not built. Redeploy the templates and restore from the archive.

## Not verified yet

Check these in Dev before Stage:

- Azure accepts all resources, quotas and policies in your subscription.
- Job submission and `az acr import` work with public access disabled.
- Real AutoML training: the image, model folder and prediction format. Tests use stub models.
- Fabric accepts the item definitions, the notebook connection in the pipelines and the settings
  library, and the pipelines run as the workspace identity.
- That identity can read the certificate, and `CREATE USER ... TYPE = E` works in the SQL database.
- The portal reaches the SQL database through the outbound rules `Sql` and `PowerBI`.
- Sign-in without a secret, and the custom email role on both email resources.
- The query behind the alert *No Fabric job in three hours*.
- If your tenant blocks public access to Fabric, the Fabric workflow needs a private runner.
- Uploads to the immutable archive and release store.
- The access tests in [security-permissions.md](security-permissions.md#required-negative-tests).
