# CORA MLOps infrastructure readiness

## Assessment

The supplied *PWC CORA – AutoML Financial Forecasting* draft is enough to design a **logical target architecture**: a DEV-only Azure Machine Learning workspace for training, isolated STAGE/PROD batch scoring, gated promotion, and controlled publication to Fabric. It also gives useful security boundaries and delivery gates.

It is **not yet enough to produce a complete production-ready deployment**. The document labels D1–D6 and G0–G3 as proposed/pending, and it does not supply the concrete subscription, network, policy, identity, quota, and service configuration values needed to deploy. Reuse of the existing Azure tenant, Fabric workspace, and Entra ID is the design basis, not proof that the required resource permissions or data paths exist.

A parameterized Bicep scaffold is in [`infra/`](infra/README.md); it is deliberately incomplete and does not deploy anything by itself. Do not treat any proposed architecture detail as approved until the relevant owner records a decision.

## Microsoft accelerator approach

Use Microsoft material as selectively adapted patterns:

- **Azure AI Landing Zones:** align to the existing landing zone, policies, diagnostics, and network ownership; do not deploy a replacement landing zone.
- **Azure MLOps v2:** reuse appropriate source-control, repeatable training, model packaging, and promotion patterns. Adapt it to existing-platform reuse and the proposed DEV AML + STAGE/PROD Functions boundary; do not deploy it wholesale.
- **Azure ML SDK v2 forecasting examples:** use as training/evaluation references, then adapt to the approved financial data contract and Finance validation.
- **Microsoft FinnTS:** optional research/comparator only, not a required Azure resource or deployment accelerator.

Pin the chosen accelerator/reference repositories and versions during design. The scaffold follows the documented isolation and environment-separation patterns; it does not vendor or claim to implement an accelerator. It references existing resources through parameters and must create only approved new resources. Keep connection secrets out of parameter files; prefer managed identity and federated CI/CD identity. Fabric data movement and workspace configuration must be separately proven and are not covered by this scaffold.

## Decisions required before executable IaC

| ID | Decision / information to provide | Owner(s) in draft | Status |
|---|---|---|---|
| D1 | Confirm subscription placement, resource-group count (3 or preferred 4), ownership, and isolation boundaries. Supply subscription ID and approved RG naming/ownership convention. | Cloud Ops / NIS | Pending |
| D2 | Name the existing Fabric capacity, workspace, Lakehouse/OneLake targets; approve the snapshot-ingestion and forecast-publication mechanisms, identities, and supported routes. Prove Fabric ↔ exchange-storage connectivity rather than assuming a private route. | Fabric / Security | Pending |
| D3 | Select Azure region and residency; confirm allowed service SKUs, AML/Functions quota, private endpoint and DNS support, and any network connectivity prerequisites. | Cloud Ops | Pending |
| D4 | Approve identity model and role scopes for training, Stage, Prod, publisher, and CI/CD. Choose GitHub Actions or the PwC standard; provide federation/environment protection details and named Prod approvers. | Security / DevOps | Pending |
| D5 | For the PoC, provide source/curated schemas, sample data contract, business units and driver tree, fiscal calendar/cutoff, horizon, KPI formulas/thresholds, hierarchy/allocation/reconciliation rules, and version approval process. | Finance | Pending |
| D6 | Provide expected series/row counts, model/artifact size, run duration, concurrency, and schedule. Decide whether Functions computes the batch or coordinates a separate private batch worker; select runtime/OS and Premium plan constraints. | ML / Operations | Pending |
| INF-1 | Provide existing hub/VNet/subnet IDs, address allocations, peering/routing/firewall and approved egress requirements, private DNS zone ownership/links, private endpoint approvals, and public-network-access policy. Confirm whether the shared RG/networking arrangement is permitted. | Cloud Ops / NIS | Pending |
| INF-2 | Specify which dependencies are reused versus new: logging/monitoring destination and retention, Defender, Key Vault, storage, registry, artifact store, and backup/recovery. Define storage isolation, encryption, lifecycle, RTO/RPO, and cost/budget controls. | Platform / Security / Operations | Pending |
| INF-3 | Provide deployment permissions and resource-provider registration expectations; policy exemptions (if any), naming/tags/locks, diagnostics baseline, and deployment environment boundaries. | Cloud Ops / DevOps | Pending |
| INF-4 | Pin accelerator/reference versions and approve the component reuse/adaptation list. Confirm the four-RG preferred topology or approve the three-RG alternative with equivalent per-environment boundaries. | Architecture / Cloud Ops | Pending |

### Values that can be parameters after design approval

Examples include target subscription and deployment location; approved resource-group names; existing network, DNS, and monitoring resource IDs; existing storage or registry references where explicitly approved; and environment-specific sizing/naming values. The chosen network topology, Fabric transfer mechanism, isolation model, and compute responsibility are architecture decisions—not safe defaults to hide behind parameters.

Do not pass tenant secrets, storage keys, or other credentials in parameter files. Obtain deployment authorization through the approved operator/federated identity and use managed identities for service-to-service access wherever supported.

## Readiness gates

1. **G0 – Data/design:** Finance supplies and approves the pilot data, KPI, calendar, hierarchy, and input/output contracts.
2. **G1 – Security topology:** Cloud Ops/NIS approves policy fit, network/DNS ownership, and a tested Fabric-to-exchange path; privacy/TRA/DPRA route is known.
3. **G2 – PoC acceptance:** Finance/ML approve leakage-safe backtests, quality thresholds, reconciliation, and model packaging.
4. **G3 – Production readiness:** identity/network negative tests, gated promotion, RLS validation, monitoring, rollback/replay, and runbook are accepted.

No production activation before the release-blocking conditions in the design draft are met. Existing CORA production-readiness findings remain on their existing remediation path; this extension does not close them.
