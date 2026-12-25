# Security investigation and deployment acceptance

## Status and boundaries

`infra/` defines the network, identities and roles, but no Azure or Fabric environment has been
deployed or verified. A successful local test or `validate-environment` command is not evidence of RBAC,
network isolation, encryption configuration, retention enforcement or delivery.
`--for-activation` checks configuration completeness and recorded approval flags;
it cannot establish that their assertions are true. A protected release must
validate the evidence independently.

The full source workbook includes future holdout truth. Only a trusted intake
identity may read it. `ingest` requires disjoint publication and evaluator paths
and refuses existing published output or an evaluator root open to other users.
Local path checks do **not** prevent the
same user/process from reading both locations. The security finding remains open
until deployed training identities fail every source-workbook/holdout access test.

## Identities that the templates create

| Identity (`id-kpi-<env>-...`) | Used by | Data access |
|---|---|---|
| `trainer` | Training cluster | Read `published`; write `forecasts`. Stage writes the release store; Prod only reads it |
| `scorer` | Scoring cluster | Read `snapshots`; write `forecasts` and `archive` |
| `evaluator` | Evaluator cluster | Read `intake` and `forecasts`; write `published` and `truth` |
| `workspace`, `evaluator-workspace` | Azure ML services | Their own workspace storage and vault; no KPI data |
| `encryption` | Storage accounts | Use the encryption key |
| `github-ops`, `github-evaluator` | Workflows in `<env>` and `<env>-evaluator` | Submit jobs in their own workspace; no KPI storage role |
| `github-infra` | Workflows in `<env>-infra` | None by default, but it can grant data roles |
| `github-fabric` | Workflows in `<env>-fabric` | No Azure role. *Contributor* in the Fabric workspace, so it can read it |
| `portal` | Dashboards | SQL role `kpi_portal`; pull images. No storage, vault or ML role |
| Fabric workspace identity | Fabric pipelines | Write `snapshots`; read `forecasts` and the notebook certificate |
| `kpi-notebooks-<env>` (Entra application) | Fabric notebooks | SQL role `kpi_job`; send email; call the language model; submit jobs in the main workspace |

A job submitter can run code as any cluster identity in the same workspace. That is why the
evaluator has its own workspace. The remaining risks are in
[deployment.md](deployment.md#known-limits).

## Full responsibility matrix

The rows below are responsibilities, not Azure role
names. Resolve each to the narrowest supported role/data action and scope; record
the exact role definition and assignment in the environment evidence.

| Principal | Allowed data/actions | Must be denied |
|---|---|---|
| Restricted intake | Read source workbook; publish approved historical partitions; write evaluator truth | Model promotion, application administration |
| Trainer | Read approved training/validation assets; write training artifacts | Raw workbook, test/holdout tuning, evaluator storage, release approval |
| Batch scorer | Read pinned model, approved as-of snapshot; write staged predictions | Holdout, production model mutation, notification recipients |
| Archive writer | Create unique archive objects and receipts | Archive policy changes/deletion, recipient directory |
| Fabric orchestrator | Start/poll approved batch jobs and validated notebooks | Unrestricted code execution with trainer/evaluator identities |
| Anomaly evaluator | Committed predictions and eligible actuals; create anomaly intents | Promotion and email sender identity |
| Delivery job | Resolve authorized recipient; read the SQL queue; send approved template; audit outcomes | Subscription ownership changes, archive policy changes |
| Retention worker | Read verified policy/hold registry; delete only eligible objects | Clear legal holds or reduce locked retention |
| Portal consumer | Own authorized KPI/node views and subscriptions | Other subscribers, unauthorized ancestors/descendants, workspace write |
| Notification operator | Scoped queue inspection/replay | Automatic financial access, silent bulk audit deletion |
| Data steward | Approved business policies and data permissions | Unreviewed code release |
| CI deployer/promoter | Scoped approved deployment and registered model versions | Raw financial datasets, evaluator truth, self-approval |

Use distinct principals and stores per environment. No shared production
connection strings or developer identities in pipelines. Operational administration
does not automatically imply financial-data authorization.

## Investigation procedure

1. Inventory capacities/SKUs, regions, tenants, workspaces, source table owners,
   sensitivity labels, Entra groups, Conditional Access, PIM and approved network
   ingress/egress. Record GA/preview status and licensing of every chosen feature.
2. Resolve actual runtime identity for scheduled, manual and API-triggered Fabric
   pipelines/notebooks. Verify tenant service-principal settings, workspace roles,
   connections and cross-workspace access. Do not equate workspace identity with
   item owner or assume any Spark token is a workspace-identity token.
3. Test Fabric to Azure ML submit/poll, approved source snapshots, private Blob,
   email service, SQL, certificate vault and approved LLM endpoint.
   Record DNS results, endpoint IDs, protocol, principal and success/denial.
4. Evaluate tenant versus workspace Private Link, managed private endpoints,
   outbound restrictions, notebook parameter cells, deployment APIs and variable
   library support together. Reject unsupported combinations; do not make a
   datastore public to make an integration work.
5. Test the portal with two people who have different access roles, and raw OneLake and
   SQL access separately. If you add Power BI reports, test RLS/OLS, exports, Build
   permission, saved reports and embed tokens too.
   Workspace Admin/Member/Contributor privileges are not a viewer RLS boundary.
6. Confirm actual email-provider connectivity and data processing policy. Any
   required public service endpoint is an explicit reviewed egress exception,
   not a claim that the entire system is private. Verify sending domains,
   throttling, delivery events and suppression handling.
7. Test locked Blob retention/legal holds, approved maintenance and restore from
   archived inputs/models/configuration. Fabric append-only history alone is not
   immutable storage. Separate recipient PII retention from financial WORM records.
8. Test GitHub trust conditions, protected environment approval, private deployment
   runners, untrusted PR/agent isolation and artifact identity before promotion.

## Required negative tests

- Trainer cannot list, read, mount, register or indirectly fetch workbook/holdout,
  even through broad inherited storage/workspace roles or shortcuts.
- Dev cannot read Stage/Prod source data, logs, artifacts or recipient directories.
- Untrusted PRs/agents cannot obtain production OIDC identity or deployment secrets.
- Public data paths fail where private access is required.
- A consumer cannot request another node/KPI or subscriber through changed API
  parameters, report filters, exports, token requests or cached artifacts.
- Permission revocation suppresses unsent detailed email and unauthorized replay.
- Locked archives and legal holds survive attempted overwrite/deletion and
  ordinary notebook retention overrides.
- Worker, replay operator and ordinary data writer cannot erase audit evidence.

For each test, retain environment/resource scope, code/config/role versions,
principal object ID, operation, expected decision, sanitized actual result and
independent reviewer. Never log access tokens or data contents as evidence.

## Release blockers

The current environment templates intentionally contain null deployment inputs and
false readiness assertions. No cloud activation is permitted until exact
identities, private routes, legal retention, business gates and recovery evidence
are independently approved. An application configuration flag cannot bypass this.

Approval flags are accepted only from the environment YAML, so branch protection and
required reviewers on `config/environments/` are part of this control. Neither is
configured by this repository; until they are, anyone with write access can change them.

Reference guidance:

- [Fabric workspace identity](https://learn.microsoft.com/en-us/fabric/security/workspace-identity-authenticate)
- [Fabric Private Link limitations](https://learn.microsoft.com/en-us/fabric/security/security-workspace-level-private-links-support)
- [Blob immutable storage](https://learn.microsoft.com/en-us/azure/storage/blobs/immutable-storage-overview)
- [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use)
