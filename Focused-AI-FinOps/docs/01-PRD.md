# Unified AI FinOps: product requirements

Status: proposed planning baseline. Decisions and platform capabilities requiring validation are identified below. This supersedes the earlier export-and-publication-first MVP for this project.

## 1. Objective and scope

Provide a scalable, customer-owned Fabric solution that consolidates AI usage from authorized Microsoft Foundry resources and applications, GitHub Copilot and Microsoft 365 Copilot. Normalize provider token usage without losing its meaning; attribute evidence to users, applications, agents and cost centers where supported; and show usage, reported provider amounts and retail-based estimates without confusing them.

An organization may consolidate multiple Foundry projects, resources, resource groups, subscriptions and separately authorized Entra tenants. A tenant can also operate independently. Source scope selection is explicit; tenant membership alone never grants access or authorizes data transfer.

### MVP

- Read permitted Foundry diagnostic logs and OpenTelemetry observations from configured Log Analytics/Application Insights sources, including multiple projects and tenants.
- Collect authorized GitHub Copilot enterprise or organization AI-credit and premium-request usage reports; capture token and monetary fields only when returned and understood.
- Offer Microsoft Graph Copilot credit reports as a separately consented, read-only experimental beta connector, disabled by default; its absence must not prevent the rest of the MVP.
- Normalize usage, identify supported user/app/agent and cost-center relationships, and produce Fabric Delta tables, a semantic model and minimum reporting.
- Estimate eligible Foundry usage using Azure public retail rates; expose estimated showback, coverage, unallocated amounts and unknown attribution. Actual financial data is not invented.
- Provide tested mapping definitions and validation for FOCUS 1.3, 1.4 and 1.5, with compatible evolution for future versions.
- Provide deterministic synthetic mode and gated real-tenant validation; do not claim production readiness from mocked tests.

### Out of scope

Provisioning or integrating FinOps Toolkit/Hub or Azure Cost Management exports; consuming contracted price sheets; invoice reconciliation; automated intercompany journal postings; required Agent 365 or gateway; mandatory prompt/response capture; cross-tenant raw-data shortcuts. A future adapter may ingest authorized billing data and customer-agreed rates without changing usage semantics. GitHub source-reported amounts remain distinct from Foundry estimates.

## 2. Functional requirements

| ID | Requirement and acceptance |
|---|---|
| SRC-01 | Register explicit tenant, subscription, resource, workspace, project and time-scope allowlists. Discover only authorized resources; report unsupported, denied and unknown separately. Never silently include a newly discovered scope. |
| SRC-02 | Read Foundry `RequestResponse` and `AzureOpenAIRequestUsage` where configured and supported, plus approved OTel spans. Preserve source, tenant, resource, timestamp, deployment/model, schema and available correlation IDs. Coverage differs by deployment and model; absent values remain null. |
| SRC-03 | Ingest GitHub AI-credit and premium-request reports at their source grain, preserving units, gross/net fields, optional token fields and provenance. Do not equate reported amount with settled invoice without evidence. Avoid overlapping enterprise and organization feeds. |
| SRC-04 | When explicitly enabled, read supported Graph beta M365 credit reports with least-privilege consent. Credit quantities are not tokens or currency. Different user, group, service and funding reports may overlap and must not be added as independent totals. |
| SRC-05 | Collection is read-only. Source configuration and diagnostic enablement are separate, explicitly authorized operations. No prompt, response body, secrets or unapproved identity metadata by default. |
| NRM-01 | Version provider/source/protocol/deployment-specific rules. Preserve reported and derived values, units, inclusive/exclusive subset semantics, completeness, source and normalization version; never infer cache hits or fabricate missing tokens. |
| NRM-02 | Separate input, output, cache read/write, reasoning and modality categories when reported. Avoid summing subsets into totals twice. Incomplete streams, retries and conflicting observations are visible rather than silently reconciled. |
| ID-01 | Capture independently evidenced user, application and agent references when present; multiple roles may coexist for one event. An authenticated service principal or managed identity is not automatically an end user. Use `unknown` plus reason when unsupported. |
| ID-02 | Import only approved native ownership/cost-center metadata and optional authoritative customer mappings. Resolve identities with tenant/provider-qualified IDs and explicit effective-dated mappings; never join solely on name or email. Record authority, precedence, rule version, confidence and ambiguity. |
| ALLOC-01 | Apply effective-dated, approved cost-center rules to eligible usage and estimates exactly once or mark `unallocated`. GitHub native cost centers are used where returned; Foundry tags/project metadata and M365 user/group data are attribution inputs, not assumed authoritative cost-center assignments. |
| COST-01 | Price only eligible Foundry token categories with verified region, model/deployment/SKU, rate/unit, time and currency matches to Azure public retail data. Mark `retail_estimate`, rate provenance and completeness. Unsupported or ambiguous mappings are unpriced, never zero. No negotiated-rate or actual-cost claim. |
| COST-02 | Showback and chargeback candidates use transparent, owner-approved allocation and rate rules. A finance-approved internal transfer process is required before treating estimates as chargeback; no postings are automated. Keep different currencies, tokens, credits, premium requests, GitHub reported amounts and retail estimates separate. |
| FOC-01 | Maintain version-specific FOCUS 1.3/1.4/1.5 field mappings and validation rules, including relevant differences and missing requirements. Classify outputs as operational, FOCUS-aligned/derived or validated conformant financial datasets; never claim conformance from metadata enrichment alone. |
| FAB-01 | Land minimized source evidence and normalized usage in the collection/augmentation boundary. Publish only approved curated datasets to a separate Fabric analytics boundary for unit-safe reporting. Preserve audit lineage and source freshness; Fabric reporting principals cannot read collection storage or identity mappings. |
| FAB-02 | Support bounded parallel collection and incremental, retryable partitioned loads. Publish only complete, validated batches; partial source failures retain last valid outputs and report stale/incomplete status. Prevent duplicate processing and overlapping-source double counting. |
| SEC-01 | Require per-tenant authorization, source-level least privilege and approval before central consolidation. Collection/augmentation and Fabric analytics use separate identities and storage; only approved curated data crosses the boundary. Restrict raw and identity data; validate report and underlying Lakehouse/SQL permissions independently. Cross-tenant revocation stops future access; already copied data follows approved retention and cannot be recalled automatically. |
| OPS-01 | Provide read-only preflight, health and coverage per tenant/source, source watermarks, late-arrival handling, bounded backfill, schema-drift alerting, replay and correlation IDs. Seven-day replay is a configurable initial default, not a guarantee of upstream completeness. |

## 3. FOCUS and attribution

FOCUS defines billing cost-and-usage datasets and supports allocation concepts, including split allocation, allocation method and tags. Version-specific rules differ; consult the applicable specification before using these fields. FOCUS 1.5 also describes AI model billing dimensions and token direction/cache action in billing data. It does **not** by itself collect telemetry, infer a person's identity, prescribe an organization's cost-center hierarchy or guarantee a request-to-bill join. Our identity resolution and allocation policies are customer-controlled extensions, not automatic FOCUS conformance.

The canonical operational dataset is not a FOCUS billing dataset. Versioned projections can map evidenced fields and report missing mandatory requirements; no synthetic billed costs, invoice identifiers or zero placeholders may be fabricated to pass validation. A future real financial feed can be separately validated against the declared target specification.

## 4. MVP evidence and reporting

Minimum pages: overview, Foundry token usage and coverage, GitHub credits/requests, opt-in M365 credits, cost-center showback, and data freshness/attribution. Every view identifies source, scope, unit, as-of time and rate/amount type; unknown and unallocated remain visible. Monetary showback is labeled retail estimate. User-level reporting is privacy-gated, not generally enabled.

Release evidence: synthetic multi-tenant scenarios, independent identity and permission checks, no unauthorized cross-tenant rows, explicit price/rate provenance, deterministic allocation and replay, token subset and null tests, versioned schema and FOCUS checks, and documented operational recovery. Live Azure/Fabric/GitHub integration in authorized test environments is required before production readiness; Graph beta is not part of a production SLA.

## 5. Decisions and open gates

- Initial retail estimate currency is USD unless the customer explicitly selects a supported currency and an approved conversion policy. Retail API non-USD prices are reference values; no implicit FX conversion.
- Customer must approve source tenants, geographic transfer, identities, person-level retention, allowed user-to-cost-center mapping and chargeback policy before enabling them.
- Select representative scale, query budget, freshness and capacity targets with the customer before a production commitment. The implementation plan uses an explicit synthetic benchmark only as a qualification test.
- GitHub and Graph endpoint/version availability, Fabric execution identity support and actual source RBAC require verification in each tenant; do not assume permissions from a role name alone.

## References

- [FOCUS 1.3](https://focus.finops.org/docs/specification/v1-3/), [1.4 cost and usage](https://focus.finops.org/docs/specification/v1-4/datasets/cost-and-usage/), [1.5 cost and usage](https://focus.finops.org/docs/specification/v1-5/datasets/cost-and-usage/) and [1.5 AI model billing](https://focus.finops.org/docs/specification/v1-5/features/ai-model-billing/).
- [Foundry diagnostics](https://learn.microsoft.com/en-us/azure/foundry/how-to/diagnostic-logging), [GitHub billing usage](https://docs.github.com/en/rest/billing/usage), [M365 credit reports](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/admin-settings/cost-management/usage-reports-overview) and [Azure retail prices](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices).
