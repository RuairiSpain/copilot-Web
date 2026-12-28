# Unified AI FinOps: architecture

Status: proposed. Validate platform capabilities and security in authorized test tenants before production. API examples are not claims of verified tenant support.

## 1. Boundaries and flow

```text
Tenant A: Foundry / App Insights / Log Analytics -- scoped reader --\
Tenant B: Foundry / App Insights / Log Analytics -- scoped reader ---+--> collection storage
GitHub enterprise/org billing reports ------------ scoped reader ---+       |
M365 credit reports [beta, opt-in] --------------- scoped reader ---/        v
                                                     minimized evidence -> normalization
Customer-approved identity/cost-center mappings -----------------------> attribution
Azure public retail pricing snapshots ---------------------------------> estimation
                                                                            |
                                      approved curated publication -> separate Fabric storage
                                                                            |
                                                               validated Gold -> semantic model
                                                                                  -> reports
Future: authorized Toolkit/native billing + contracted rates --> separate financial facts
```

Default production trust boundary is per source tenant and approved destination. Choose per-tenant local collection followed by approved, minimized transfer or an explicitly consented central reader; do not assume either deployment path works cross-tenant without tenant-specific testing. Neither path requires source billing administrator credentials. Each source tenant authorizes a principal in its own tenant; test token acquisition, data access, network paths, revocation and intended region. A multitenant application may require a tenant-local service principal and admin consent; managed identity support is platform- and path-specific.

Use separate deployment, read-only collection, Fabric processing, mapping administration and report identities. Tenant consent, resource RBAC, network access and publication to the central analytics tenant are independent controls. A denied tenant must not expose data or block other authorized tenants silently; mark its coverage unavailable and keep its last valid data stale.

Collection/augmentation storage and Fabric analytics storage are physically separate and have independent identities, credentials, permissions and network controls. A publisher reads approved, minimized data from the collection boundary and writes only the approved curated output to an isolated publication destination; Fabric reads only that destination. Fabric analytics and report identities have no access to collection storage, source credentials or the identity mapping vault. The approval authority is separate from the publisher. These controls are design requirements, not implemented infrastructure.

### Experimental storage isolation template

`infrastructure/isolated-storage.azuredeploy.json` is an **unvalidated
infrastructure draft**, not an operational publication boundary. It describes
three new ADLS Gen2 accounts in one resource group: collection, incoming
handoff, and approved analytics data. It creates distinct user-assigned
identities and grants:

| Identity | Intended data access |
|---|---|
| Collector | No data access by default; evidence write access requires a separate post-lock grant |
| Augmenter | Read evidence and mappings; read/write/delete curated candidates |
| Mapper | Read/write/delete mappings |
| Publisher | Read candidates; read/write/delete incoming handoff |
| Approver | Read incoming; read/write/delete approved data |
| Analytics | Read approved container only |

These are intended Azure RBAC assignments, not evidence of effective access.
The draft disables public network access, shared-key authorization, public
blobs and the trusted-services network bypass; it supplies no private
endpoints, DNS or Fabric connectivity, so workloads cannot use it as-is.
Shared-key denial does not prohibit Entra-authorized user-delegation SAS.
The deployer must protect management-plane access, identity attachment,
inherited role assignments, ACLs and delegation paths; any of these can defeat
the intended separation. The accounts share a resource group and administrative
trust boundary. Stronger isolation and tenant-specific resource groups or
subscriptions require separately reviewed deployment and policy.

The evidence container receives a time-based retention policy using the
mandatory `evidenceRetentionDays` parameter. Role assignments depend on policy
creation, and protected append writes are not enabled. **No collector write
role is created by this template.** The policy is created
**unlocked**: a management-plane principal can alter or remove it until an
authorized administrator independently reviews and locks it. Locking is
irreversible and may prevent required deletion for the selected interval.
Before ingesting data, confirm the approved retention and privacy policy,
lock the policy, independently verify its state, grant the collector only the
required evidence-container access, and test allowed creates and denied
overwrites/deletes. That approval and post-lock grant are not automated.
Deployments that used an older version must explicitly revoke any prior
collector evidence write role and the old account-scoped analytics reader;
incremental deployments do not remove obsolete assignments. Do not rely on this
draft for preexisting data: existing
expiration settings can outlive a policy change. Azure's
[container immutability guidance](https://learn.microsoft.com/en-us/azure/storage/blobs/immutable-policy-configure-container-scope)
describes these limitations. Protect administrative policy access and review
any inherited access independently. Writes must use an API compatible with the
policy; no collection writer has been tested against it.

The separate approver identity has permission to overwrite and delete approved
data: the template does **not** implement independent human approval, content
validation, immutable approved snapshots, approval-record storage,
or an audit service. An experimental single-artifact transfer helper is
described below, but is not deployed or an enforced approval boundary.
Approval and transfer must be implemented and
independently verified before customer data moves. For Fabric, separately
configure a supported connection principal and a narrowly scoped
[trusted-workspace access rule](https://learn.microsoft.com/en-us/fabric/security/security-trusted-workspace-access)
or reviewed private networking for the approved account only. The documented
Fabric shortcut path may require an independently reviewed account-level
Storage Blob Delegator role in addition to container-scoped access; this
template does not grant that role or configure a Fabric connection. The draft's
analytics managed identity is not evidence that a Fabric connection supports
that identity. Verify allowed and denied principals across Blob, DFS, OneLake,
SQL and semantic-model paths, including inherited access and control-plane
changes. No Azure deployment, platform validation or live denial test has run.

The template's `namePrefix` must contain 3–10 lowercase letters or digits;
generated account names can still collide globally. Storage is `Standard_LRS`
and no backup policy is configured. Do not deploy the draft for
customer data without approved architecture, tenant consent, network design,
budgets, policy, identity ownership, recovery and security review.
[Azure Storage RBAC](https://learn.microsoft.com/en-us/azure/storage/blobs/assign-azure-role-data-access)
and [Shared Key restrictions](https://learn.microsoft.com/en-us/azure/storage/common/shared-key-authorization-prevent)
describe the underlying platform controls and their limitations.

### Experimental approval-bound artifact transfer

`transfer_approved_artifact` reads a bounded approval record from a separately
configured authority container, reads the exact ETag-pinned incoming artifact,
checks its byte length and SHA-256 digest, rechecks the approval ETag and
validity interval, then conditionally creates one approved JSON blob. Existing
output is accepted only when its bytes match. Authority, incoming and
destination must be in three different storage accounts. Operators must
independently ensure the destination account is also distinct from every
collection and mapping account.
The helper takes separate tokens for authority, incoming and destination, but
different token strings do not prove different principals or permissions.

The immutable authority record is stored at `decisions/{approval_id}.json` and
has exactly these fields: `schema` (`curated-approval/v1`), `decision`
(`approved`), `approval_id`, `candidate_id`, `candidate_account`,
`candidate_container`, `candidate_etag`, `candidate_sha256`,
`candidate_bytes`, `destination_account`, `destination_container`,
`valid_from` and `expires_at`. IDs are canonical non-nil UUIDs; the digest is
lowercase SHA-256 hex, the byte count is 1 through 16 MiB, and timestamps use
UTC `YYYY-MM-DDTHH:MM:SSZ` with an exclusive end. The candidate must reside at
`handoff/{candidate_id}.json`; output is
`approved/{approval_id}.json`. The supplied configuration and both IDs must
match the independently stored record. The clock must be synchronized;
validity is checked before submission, not atomically with the Blob write.
Uploads can finish after expiry, with no guaranteed upper bound on the delay.

**This is not authorization or content validation.** A separate trusted
authority must inspect and approve the exact minimized bytes, create and
protect the record, and be independent of the transfer identity. Lock and
verify suitable immutable retention for approval records and approved output;
restrict transfer credentials to read-only authority and incoming access and
create/read access to approved output. Prevent inherited, management-plane,
SAS, ACL and identity-attachment bypasses. The current template does not
provision the authority store, immutable approved output, those identities or
networks, and its approver can delete or overwrite approved blobs. A record
field, hash, ETag or caller token does not establish human approval or RBAC.
Approval records and digests are potentially sensitive metadata and must stay
within the collection/approval boundary.
Mutable approval records can change between the final check and write;
revocation and atomic cancellation are not implemented. Use an independently
approved short validity policy and do not rely on expiration for immediate
revocation. `reconcile_approved_artifact` reads the current approval and
destination bytes without writing, even after expiry. A match does not prove
who wrote the artifact, when it was written, or that its transfer was
authorized. After expiry the transfer helper will not retry a write. Audit and
data-retention policy are external. The helper moves one bounded `.json`-named blob as opaque bytes; it does not
validate JSON syntax. It does not move a Delta table or perform multi-table
Fabric publication and has not been tested against live Azure.

## 2. Source adapters

Adapter contract: source kind, tenant, explicit scope, source/API version, permission requirements, time window, continuation/checkpoint, status and provenance. Return `complete`, `partial`, `denied`, `unsupported` or `failed`, with structured errors. Reject unapproved scopes and cap concurrency per source/workspace. No success-shaped empty datasets on error.

- **Foundry:** query configured workspaces by bounded time and resource scope. Parse `RequestResponse` and `AzureOpenAIRequestUsage` source-specific properties; detailed token fields may be arrays or null and short/long-context and cache-TTL categories differ. OTel spans are an independent source. Resource/operation correlation is evidence-based, not guaranteed.
- **GitHub:** choose enterprise *or* disjoint organization feeds per scope/time. Keep credits, premium requests, optional token counts and amounts in native units and source grain. Capture source filters and pagination; unknown monetary semantics are not labeled invoice actual.
- **M365 beta:** default disabled. Read only independently approved reports and application/delegated permissions. Daily user/group/service and monthly funding outputs are alternative/overlapping grains, not additive. Preserve continuation and reread windows; partial pagination never publishes as complete.
- **Identity/cost center:** accept approved native identifiers and customer-supplied effective-dated mappings. Optional directory access is separately configured and minimized. Neither names nor mutable emails prove identity equivalence across tenants.
- **Retail rates:** periodically collect and version approved Azure Retail Prices API results. Match uniquely by service, region, model/deployment, meter/SKU, token category, effective time, rate unit and currency. Handle pagination, tier/price types, pricing unit conversion, historical gaps and ambiguous candidates. Retain rate snapshot and evidence; never assume the API has every historical rate. PTU/shared capacity, third-party/Marketplace and missing SKU mappings remain unpriced unless a documented applicable rate exists.

## 3. Normalization and deduplication

Apply rule selection keyed by source, provider, protocol, API/schema version and model/deployment capabilities. Registry entries include rule ID/version, input paths, semantic definitions, effective dates, source documentation and observed validation status. Unknown or ambiguous rules yield quarantined or explicitly unnormalized observations.

Canonical observation stores source-native ID, source/tenant/resource/time, observation grain, model and deployment, `input_total`, `output_total`, cache reads/writes and reasoning subsets, token units, reported/derived/estimated status, stream completion, rule version, lineage and coverage. Additional modality and TTL categories use a versioned child relation. Missing is null plus reason, not zero. Preserve source totals and conflicts; derive only when documented relationships and all necessary values exist. Multiple OTel metrics and spans can represent different grains: counters, histograms and per-request records are never automatically interchangeable.

Within a source, deduplicate re-delivery before projection using a validated source-native stable key and version/window. `curate_token_observations` collapses exact repeats and quarantines conflicting records sharing a verified source key before native IDs are removed from reporting measures; it cannot establish that an ID is stable or canonical. Distinct events can legitimately have identical reporting dimensions and must not be deduplicated by projected dimension tuples. Between Foundry diagnostics and OTel, associate only where stable source-qualified IDs and span/attempt semantics establish the same invocation; retain both pieces of evidence and choose one canonical measurement per field according to documented precedence. Retries and parent/child spans remain distinct. No approximate time/model matching or hash of mutable payload as proof of equality. If no reliable ID exists, keep observations source-separated, label potential overlap and exclude unsafe combined totals.

GitHub API report dimensions and M365 user/group/service/funding reports can overlap; configure one canonical measure and grain for each aggregation, retaining alternate views without adding them. If coverage changes or a partial response arrives, do not advance the completed watermark.

## 4. Identity, allocation and retail estimation

Store tenant-qualified observed identifiers separately from approved pseudonymous reporting keys; use access-controlled mapping and a customer-controlled secret for keyed pseudonymization where required. Pseudonymized records can still be personal data. User, agent and application associations are independent: an agent or service identity does not prove which person initiated a request. Cross-tenant resolution requires an approved mapping and proof of authority.

Cost-center assignment is effective-dated with `owner_kind`, qualified owner key, cost center, authority, effective interval, priority, rule/version, approval and resolution status. At each event time select exactly one unambiguous approved mapping per allocatable measure; otherwise assign `unallocated`. Do not distribute a group-level record to people without an approved allocation rule and evidence. Prevent double counting when the same person/app/agent appears in the same event. Source-native and corporate mappings require documented precedence, conflicts and audit.

Use fixed-decimal arithmetic, explicit unit conversion and a currency per estimate. Model input/cache/output charges only when the category is disjoint and the applicable rate is unambiguous. Record known priced amount, unpriced usage and coverage separately. No retail estimation is a provider invoice or a contractual price. Show internal chargeback candidates only through a separately approved policy and clearly label methodology, rounding, residual and provenance; do not post transactions.

## 5. Fabric data and evolution

Collection storage retains only an allowlisted, minimized usage payload with original source fields, tenant, source/version, event or reporting interval, receipt/run ID, integrity information and access classification; it is not unrestricted raw prompts or traces. Collection/augmentation maintains `usage_observation`, `token_category`, `credit_usage`, `identity_link`, `cost_center_assignment`, `rate_snapshot`, and `allocation`, each with lineage, effective time and status. Only approved projections are copied to Fabric; Fabric Bronze is the curated publication, not collection evidence. Fabric Silver and Gold contain source- and unit-specific aggregates, estimated showback, unallocated/unpriced amounts and coverage. No single measure adds tokens, credits, requests or different currencies.

Maintain canonical internal contracts and independent version-specific FOCUS projection/validation definitions for 1.3, 1.4 and 1.5. Record source version, mapping version, target version, evidence, missing fields and conformance result. Preserve source fields; accommodate removed/renamed fields through explicit migration. Never automatically promote derived operational data to validated FOCUS cost-and-usage. Future standard versions are added by a reviewed registry entry, migration and compatibility tests.

Use explicit reviewed additive Delta migrations; breaking changes require versioned tables/views, backfill, rollback and semantic-model compatibility tests. Avoid unbounded automatic schema merging. Stage batch files in consumer-inaccessible storage, validate counts and schema, then publish an atomic batch control record/pointer after all referenced Delta versions are committed. A Delta transaction on one table alone does not atomically commit multiple tables: readers must use the published batch and pinned table versions. Reprocessing uses idempotent batch keys and conditional publication; failures retain the last valid batch.

## 6. Scalable ingestion and reporting

For the baseline, use time-windowed Log Analytics queries with server-side projection/filtering and workspace/source partitioning; obey documented result, duration, throttling and concurrency limits. A partial/truncated result is not complete: split windows, retry with bounded exponential backoff and jitter, and quarantine a failing minimum window. Use controlled backfill and overlap to handle late arrivals. Stage partitioned Parquet, batch Delta writes and optimize file sizes according to measured volume; avoid high-cardinality identity partitions. Parallelism is bounded per tenant and workspace, with retries and failure isolation.

Fabric jobs are incremental and independently restartable. Track input partitions, result completeness, watermarks, lag, duplicate/overlap risk, schema drift and costs. Query load, storage layout, capacity, Spark startup and semantic-model refresh must be benchmarked; no assumed production throughput. Azure Monitor-to-Fabric mirroring is an optional future preview path, subject to security and retention assessment—not the baseline.

Use per-tenant/cost-center authorization with semantic model RLS and independently tested Lakehouse, OneLake and SQL endpoint security. Do not grant report users workspace Contributor/Member/Admin or direct broad underlying data access. Expose aggregated views and restricted identity mappings; test allowed and denied principals across each supported query path.

## 7. Source references

- [Foundry diagnostics](https://learn.microsoft.com/en-us/azure/foundry/how-to/diagnostic-logging)
- [Azure Monitor query optimization](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/query-optimization)
- [Azure retail prices API](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices)
- [Fabric Delta schema evolution](https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-schema-evolution)
- [Fabric SQL endpoint security](https://learn.microsoft.com/en-us/fabric/onelake/security/sql-analytics-endpoint-onelake-security)
- [Cross-tenant service principals](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/create-service-principal-cross-tenant)
- [OTel GenAI reference scenarios](https://github.com/open-telemetry/semantic-conventions-genai/tree/main/reference)
