# Unified AI FinOps: implementation and acceptance plan

Status: proposed backlog, not authorization to deploy, grant permissions, invoke paid models, or release personal data. Stories below are independently reviewable work packets; live integration must use explicitly approved test tenants and budgets.

## 1. Dependencies and milestones

1. **Foundation and capability verification:** settle contracts, synthetic examples, test infrastructure, privacy model, tenant connectivity, provider API contracts and price mapping. Record unverified items; do not assume a deployed feature.
2. **Usage ingestion and normalization:** implement Foundry diagnostic/OTel adapters and GitHub reports against synthetic fixtures first, then authorized read-only live tests. Implement Graph credit adapter as disabled-by-default experimental work.
3. **Attribution and estimation:** import approved ownership mappings, apply effective-dated attribution, resolve retail prices, allocate usage and expose unpriced/unallocated results.
4. **Fabric vertical slice:** batch ingestion, Delta Bronze/Silver/Gold, semantic model and minimal reports; validate multi-source replay, cross-tenant boundaries and measured performance.
5. **Hardening and release:** real-tenant end-to-end, identity and data-plane negative tests, finance/privacy signoff, operations and recovery. Invoice reconciliation now requires a separately authorized financial feed and verified invoice evidence; Toolkit, Azure export provisioning and contracted price sheets are not MVP dependencies.

The foundation contracts and authorization decisions precede adapters; Foundry, GitHub and Graph adapters can proceed independently after foundation. Attribution and pricing depend on normalized contracts; Fabric end-to-end depends on all enabled sources and versioned schemas. Graph beta failure does not block unrelated enabled sources, but the M365 report must show unavailable/stale rather than zero.

## 2. Work packets

| ID | Scope | Acceptance evidence |
|---|---|---|
| F0-01 | Python/Pydantic contracts, lint, type checks, tests, synthetic fixtures and CI; no live credentials. | Clean runner, reproducible tests, strict schema, no secrets. |
| F0-02 | Privacy/threat model, supported topology and resource-level permission matrix. | Two-tenant transfer approval, access path and retention identified; security owner reviews negative tests. |
| F0-03 | Capability matrix: APIs/versions, tenant auth, supported source fields, Graph beta limits and retail SKU matching. | Official sources, verification date and `verified`/`unknown`; no hardcoded unsupported role claims. |
| F0-04 | Canonical usage, identity, credit, rate and allocation contracts; FOCUS version registry. | Units/grains and null semantics defined; examples for 1.3/1.4/1.5 show compliant vs missing fields without invented costs. |
| S-01 | Foundry bounded query adapter for multiple approved tenants/workspaces/resources and categories; OTel ingestion. | Project and resource IDs retained where reported; denied scope excluded; truncation/partial query retried or marked incomplete. |
| S-02 | GitHub billing usage adapter with scope/feed selection. | Enterprise/org overlap is rejected or isolated; optional token fields and reported amounts remain source-labeled; pagination and throttling tested. |
| S-03 | M365 credit adapter, experimental and disabled by default. | No Graph permission needed when disabled; user/group/service/funding views cannot be accidentally summed; incomplete pages not published. |
| N-01 | Versioned source/protocol normalization registry; Foundry diagnostic and OTel rules. | Arrays/null, input/cache/reasoning subsets, schema drift, unknown schemas, lineage and multi-source conflicts tested. |
| N-02 | Protocol-specific API response/stream normalization where payloads are explicitly supplied and approved. | Test OpenAI/Anthropic semantics with synthetic fixtures, cumulative deltas, interrupted streams and missing fields. This is not a requirement to instrument or invoke every provider. |
| I-01 | Effective-dated identity links and cost-center mapping import, supported native source metadata and customer mappings. | Names alone never join; service principals are not treated as humans; ambiguous, missing and cross-tenant links remain unknown/unallocated. |
| P-01 | Azure retail price snapshot, versioned rate matching, fixed-decimal calculation and estimated showback. | Units/regions/effective times and currency verified; ambiguous or absent rates and PTU are unpriced; neither customer discounts nor actual invoice amounts assumed. |
| A-01 | Customer-approved allocation and estimated chargeback candidate model. | Exactly-once attribution per allocatable measure; estimates, unpriced usage, unallocated estimates and rounding residual displayed; no automated ledger posting. |
| F-01 | Independently authorized financial and invoice ingestion and reconciliation. | Independently verify source, completeness, invoice currency, scope and invoice-detail rules; retain unmatched and missing evidence; finance approves discrepancies and rounding policy. The bounded in-memory comparison and customer-supplied CSV parsers are not an authenticated financial feed or a FOCUS validator. |
| D-01 | Collection storage, separate approved curated publication, Fabric batch ingestion and Bronze/Silver/Gold schemas, run ledger and checkpoint. | Analytics and reporting identities cannot access collection storage or identity mappings; only approved projections reach Fabric. Replayed batch produces unchanged totals; partial source run never becomes complete. Experimental Spark staging accepts separately approved JSONL files but does not establish approval, record nonoverlap, immutable lineage or a complete publication. |
| D-02 | Explicit schema migrations, FOCUS mapping versions and multi-table Gold publication control. | Old readers remain compatible or migration fails closed; failed publication keeps old batch; manifest/control record pins table versions. |
| D-03 | Distributed source orchestration, checkpoints and late-data recovery. | Coordinate workers per approved partition, persist complete immutable artifacts before advancing a conditional checkpoint, recover ambiguous writes, detect gaps and conflicting replays, process approved revisions and late data, and verify recovery in an authorized cloud environment. Local latest-revision range recovery is bounded to SQLite and can become stale; the process-local batch runner and Blob helpers do not enforce immutability, provide cloud corrections, a scheduler, distributed quota, lease, immutable audit log or exactly-once protocol. |
| R-01 | Semantic model and minimal pages from PRD. | Tenant/cost-center RLS and direct data-plane denials tested; units/currencies never added together; freshness and unknowns visible. |
| Q-01 | Measured scalability, fault injection, multi-tenant isolation and audit. | Benchmark below plus denied principal, revoked tenant, throttling, truncated queries, one failing tenant and retry/correction. |
| O-01 | Deployment, monitoring, privacy, retention and recovery docs. | Operators can follow read-only preflight, safely disable one tenant/connector, replay data and roll back a publication. |

## 3. Representative synthetic acceptance scenarios

| ID | Input | Required result |
|---|---|---|
| T01 | Two tenants with two subscriptions each and multiple Foundry projects | Only allowlisted source resources are imported; filters show tenant/subscription/resource/project when supplied; missing project is unknown. |
| T02 | Tenant B denied after previously succeeding | Tenant A completes; B reports denied/stale; B does not receive new data and A cannot query B's records. Prior replicated data follows retention policy. |
| T03 | OpenAI-style input=100, cached=30, output=20, reasoning=5, subsets documented | Total=120; cache and reasoning are not added again. Unknown subset stays null. |
| T04 | Anthropic-style uncached=200, cache-write=300, cache-read=500, output=300 | Derived input=1,000 and total=1,300 only for the documented protocol and complete fields. |
| T05 | Diagnostic and OTel observations share a proven request/attempt ID | Select one documented canonical field measurement; retain lineage from both. Different retries remain distinct. No ID: expose potential overlap and do not sum unsafely. |
| T06 | Missing token value versus reported zero; interrupted stream; multiple cumulative deltas | Null is not zero; incomplete stream stays incomplete; cumulative deltas are not summed as independent usage. |
| T07 | M365 user, group and service reports cover the same activity | Separate reports and coverage; no combined total from overlapping grains; disabled beta needs no Graph consent. |
| T08 | Cost-center reassignment at an effective boundary; ambiguous user link | Correct center before/after boundary, no duplicate allocation; ambiguous usage is unallocated. Service identity does not become an inferred human. |
| T09 | Retail rate in USD per million tokens; matching rate absent or ambiguous | Exact decimal/unit conversion when matched; absent/ambiguous rate is unpriced, not zero. Report labels estimate, currency, rate version and unpriced coverage. |
| T10 | GitHub enterprise and overlapping org feed; token/credit fields unavailable | Configuration rejects overlap or reports separate non-additive feeds; missing values stay null and credit units stay credits. |
| T11 | FOCUS 1.3/1.4/1.5 mapping, new column and removed/renamed field | Each target validates its own schema and semantics; operational records lacking financial fields never claim FOCUS conformance; downstream compatibility checked. |
| T12 | 429, partial query, replay, failed Gold batch and late data | Bounded retries; no partial completion watermark; previous Gold batch remains visible; recovery incorporates each proven event once. |
| T13 | Report user queries semantic model, SQL endpoint and underlying Lakehouse | Authorized scope only; other tenant/cost-center and minimized raw payload access denied via every supported path. |

## 4. Performance qualification

The phrase “scalable and fast” needs measurable evidence. As an initial **synthetic qualification target, not a customer SLA or a claim of platform capability**, process 1,000,000 representative minimized usage observations across at least two tenant/source partitions into validated Gold within 60 minutes after source data is available, with no duplicate financial/usage totals after one replay. Record Fabric capacity/SKU, region, Spark configuration, concurrency, data shape, source simulation, throughput, p95 batch latency, throttles, failure recovery time and cost. Measure 100,000 and 1,000,000 rows separately and document results; do not extrapolate to production without real-source tests. Synthetic loading does not establish Azure Monitor API throughput. Negotiate real volume, per-tenant API limits, freshness and budget with the customer; revise the target if capacity/permissions or source quotas make it infeasible.

## 5. Verification and release gates

- Contract/unit tests and deterministic fixtures exercise every requirement above; version mapping tests use the published specification for each declared FOCUS version.
- Tenant owners approve identities, scopes, cross-tenant movement, retention and person-level data; finance approves retail rate use and showback/chargeback policy.
- In isolated test tenants verify documented API routes, service principal/managed identity behavior, source roles, network paths, Fabric item deployment, privacy controls, and user-level plus data-plane authorization. Test multi-tenant isolation and partial tenant outages with separate identities.
- Validate current provider and retail API contracts, source-level token/accounting semantics and rate coverage. Run optional controlled paid model tests only with explicit authorization and budget; mocks do not establish live model behavior.
- Publish operational runbooks for watermarks, error handling, retention/deletion, schema evolution, rate gaps, rollback and revocation. No actual Azure-billing or FOCUS-conformance claim without a separately verified financial dataset and full version-specific validation.
