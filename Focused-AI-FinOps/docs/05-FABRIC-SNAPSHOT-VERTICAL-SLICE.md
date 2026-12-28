# Curated Fabric Spark transformation

`aggregate_curated_usage` is a narrow Spark DataFrame transformation, not a
publisher. It accepts a DataFrame that the operator has already read from an
explicitly selected, **already-curated** Delta table, validates its contract,
and returns source- and unit-specific aggregates.

`stage_delta_aggregate` reads a pinned Delta version at a caller-selected
curated path and writes one aggregate Delta table to a new caller-selected
staging path using `errorifexists`. It does not publish the table, advance a
watermark, change any batch pointer, or authorize either path. The Spark
execution identity and storage permissions **must independently prevent
access to collection storage and unapproved data**. This implementation
does not check or enforce that boundary.

`stage_approved_jsonl` can stage one independently approved JSON Lines artifact
into a new curated Delta table before aggregation. `stage_approved_jsonl_batch`
accepts up to 1,000 independently approved files in a single Spark read; each
must have a distinct canonical approval UUID. Each line must be one JSON
object with exactly the input-contract columns below. Values must be strings or
JSON null; dates use `YYYY-MM-DD` and quantities use nonnegative plain decimal
strings with at most 26 integer and 12 fractional digits. Numeric JSON values,
duplicate keys, unknown or missing columns, invalid UTF-8 replacements,
control characters, and strings longer than 256 characters are rejected.
Each line is limited to 64 KiB, and an empty artifact is rejected. Unknown
quantities are null, not zero. The Spark workers parse the lines and validate
the row-level curated contract before writing with `errorifexists`; aggregate
overflow is checked separately during aggregation. Spark worker failures
propagate as Spark exceptions and do not publish a batch.

Each input path must exactly match independently trusted configuration and end
in the canonical non-nil approval UUID followed by `.json`. Hadoop metadata must
identify each input as a nonempty file of at most 16 MiB. This check does not
prove that its contents match an approval or that it cannot change. Glob
metacharacters in input paths are rejected. The read explicitly disables
skipping missing or corrupt files and checks that every configured file
contributes at least one row before staging. It does not deduplicate curated
rows: multiple source events can share every reporting dimension, and native
event IDs are intentionally excluded from the projection. Same-dimension rows
with different or missing quantities are valid inputs and contribute to
aggregate totals and coverage. The caller must use `curate_token_observations`
to deduplicate exact token-event replays and quarantine conflicting records by
externally verified source-native identity before projection; other source
types require their own source-grain identity rules. Once projected, staging
cannot distinguish a replay from a distinct event. The input-to-output file
lineage is not persisted in the curated table. These are point-in-time checks, not proof that the files
remain unchanged. Spark re-reads the files for
validation and writing, making external immutability essential throughout
staging. The operator must independently enforce approved-only analytics
access, source completeness, data minimization and physical path separation,
and must verify that approved files do not semantically overlap or repeat
events. Path
checks cannot detect all storage aliases or shortcuts. The transfer helper is
limited to one 16 MiB artifact at a time; batching stage reads is not a
throughput guarantee. The byte limit is per file, not per batch. Executors must
have this package installed. This path has
only been exercised with local Spark/Delta, not Fabric.
The curated Delta table contains no cryptographic provenance or approval ID.
The caller must independently retain the approval-to-Delta lineage and bind the
subsequent aggregation's `input_snapshot_id` and pinned version to that record.
This helper neither publishes nor grants access to the staged table.

The staging call requires externally assigned batch and snapshot UUIDs and a
Delta version and records all three on the output. It accepts absolute local paths or
`abfss` URIs, rejects path overlap within a recognized namespace, and disallows
URL escapes, queries and fragments. Use UUID-based Fabric paths where names
would require escaping. These checks cannot detect different OneLake shortcuts
or other aliases to the same storage; operators must verify physical separation.

## Input contract

All columns must have exactly these names and Spark types; extra columns are
rejected rather than copied to the output:

| Column | Spark type | Meaning |
|---|---|---|
| `tenant_key` | string | Curated tenant reporting key |
| `resource_key` | string | Curated resource reporting key |
| `subscription_key` | string | Verified subscription reporting key, or null when unknown |
| `resource_group_key` | string | Verified resource-group reporting key, or null when unknown |
| `project_key` | string | Verified project reporting key, or null when unknown |
| `owner_kind` | string | One resolved `user`, `application`, `agent`, or `unknown` |
| `owner_key` | string | Curated pseudonymous owner reporting key, null for unknown |
| `cost_center_key` | string | Curated cost-center key, only when allocated |
| `allocation_status` | string | `allocated`, `unallocated`, or `ambiguous` |
| `source` | string | `foundry`, `otel`, `github`, or `m365` |
| `series_key` | string | Curated key separating distinct feeds and overlap/grain domains |
| `grain` | string | Source-specific measurement grain |
| `usage_date` | date | UTC usage/reporting date supplied by the curated input |
| `measure_kind` | string | `usage`, `retail_estimate`, or `reported_amount` |
| `measure` | string | Source-defined measure/category, e.g. `input_tokens` |
| `unit` | string | Usage: `token`, `copilotCredit`, `premium_request`, `requests`, `credits`, or `ai-credits`; amounts: `currency` |
| `currency` | string | Null for usage; uppercase three-letter code format for amounts |
| `rate_snapshot_key` | string | Required retail snapshot reporting key for estimates; null otherwise |
| `pricing_method` | string | `inclusive` or `separate_cache` for estimates; null otherwise |
| `quantity` | decimal(38,12) | Nonnegative measured quantity or null if unavailable |

Other required dimensions must be nonempty; `quantity` may be null. The three
optional scope keys must be nonempty when present. Source telemetry does not
always identify a project: only independently verified associations may populate
it, and an account or deployment must not be assumed to identify a project.
Token counts must
be whole numbers; reported request and credit quantities may be fractional. The
source and measure kind restrict applicable units; the currency check verifies
format, not membership in an ISO currency registry. `cost_center_key` must be
present for allocated rows and null for unallocated or ambiguous rows.
`owner_key` must be present for a known owner and null for an unknown owner.
The producer must select one evidence-backed owner per measurement; do not
duplicate a measurement across user, agent and application associations. This
contract does not establish such an association or prove a human initiated an
agent or application request. Owner keys remain potentially personal data and
require appropriate controls. This change adds owner and nullable scope columns
to the experimental schema. `upgrade_legacy_curated_frame` validates a pinned
legacy DataFrame and adds unknown dimensions without inventing identities. It neither
writes nor publishes a migrated table; operators must explicitly manage,
review and test any table migration before using it. Legacy retail rows that
lack rate-snapshot and method metadata are rejected and must be rebuilt from
verified evidence rather than merged into an unknown pricing series.
All strings are
caller-curated labels: the code cannot establish that they are pseudonymous,
non-sensitive, or approved. **Do not place native request IDs, user identities,
credentials, or prompt/response data in any field.** The extra-column check is
not a privacy or security boundary. Operators must independently ensure the
input contains only authorized, minimized reporting data, belongs to an isolated
analytics boundary, and remains stable through validation and subsequent
evaluation. No in-memory string or flag constitutes approval.

The producer must reject quantities that cannot be represented exactly as
`decimal(38,12)` before writing the curated table. This transformation cannot
detect precision already lost by an earlier cast. Negative correction records
are not supported and are rejected rather than silently altered. The migration
helper widens the old `decimal(28,6)` quantity exactly, without rounding.

The caller must ensure records are complete, represent one consistent snapshot,
and are correctly deduplicated at their source-specific grain before projection.
This module cannot detect incomplete source runs, repeated events, overlapping
series, or inter-source relationships. Retain `source`, `series_key`, `grain`,
`measure`, and `measure_kind` in every downstream grouping: different series or sources
may overlap and must not be added without separately established evidence.
Input and output token totals, cache categories and reasoning subsets must not
be added indiscriminately. Credits, requests, tokens, reported amounts and
retail estimates are never automatically converted or combined.

## Output and use

Output groups by **all** dimensions, including date and cost center. `known_quantity` is Spark's decimal
sum over non-null values, and remains null when all values are unknown.
`row_count`, `known_count`, and `missing_count` expose coverage; a non-null
subtotal is not a complete total when `missing_count` is nonzero. A returned
zero represents known zero only. No estimate is an invoice amount. Decimal
overflow is checked; the validation and overflow checks trigger Spark actions,
and the returned DataFrame remains lazy. Spark's usual execution errors
propagate.

## Power BI-compatible staging

`prepare_powerbi_reporting` accepts one already-curated staged aggregate with
its batch and input-snapshot lineage. It rejects duplicate aggregate dimensions,
mixed lineage, inconsistent coverage counts and invalid curated dimensions.
Coverage counts are bounded to 9,007,199,254,740,991 to remain exactly
representable by common JavaScript-based report clients. Its output retains
all source, series, grain, measure, currency and rate dimensions.
It does not establish that the input is complete, deduplicated or approved.

Power BI's
[fixed decimal type](https://learn.microsoft.com/power-bi/connect-data/desktop-data-types)
has four fractional digits. The projection therefore exposes an exact
`decimal(18,4)` `known_subtotal` only when the original `decimal(38,12)` value
is exactly representable; it never rounds or truncates. `complete_quantity` is
populated only when that subtotal is exact **and** no input values are missing.
`known_quantity_text` preserves the full exact value (possibly in scientific
notation), while `precision_status` reports `exact`, `unrepresentable`, or
`missing` and `coverage_status` reports `complete`, `partial`, or `missing`.
For unrepresentable and missing amounts the numeric fields are null, not zero.
An empty input produces no rows and requires separate batch-coverage evidence.

`stage_powerbi_reporting` reads a pinned aggregate Delta version and writes this
projection to a new staging path, retaining the original lineage and the
aggregate Delta version. A distinct output path is required, but path checks
cannot detect storage aliases. It does not publish or register the table.
The projection includes lowercase hexadecimal UTF-8 encodings of the tenant,
resource, subscription, resource-group, project, cost-center, series, grain,
measure and rate-snapshot keys where present.
These preserve case distinctions in
simple case-insensitive text comparisons; they are reversible encodings, not
pseudonymization, identity verification or authorization. An independently
approved access-grant source must compute the same encodings and treat a null
cost center as a separate explicit grant, never a wildcard.

## Experimental Power BI semantic model

`powerbi/FocusedAIFinOps.SemanticModel` is an **unvalidated template**, not a
deployed reporting solution or security boundary. Its Import partitions read a
single operator-supplied SQL endpoint and database: `ReportingTable` identifies
an independently approved immutable reporting table, `ReportingBatch` specifies
its expected batch UUID, and `GrantsTable` identifies a separately administered
grant table in the `dbo` schema. Set `AnalyticsServer` and `AnalyticsDatabase`
as well. The model rejects a reporting table with zero rows, mixed lineage or
a different batch ID; this is not proof of immutability, completeness, approval,
or protection against changing data while it is being read. Publication of a
pinned batch through a SQL endpoint has not been implemented.

The grant table must contain only approved rows with `principal_name` (the
verified value returned by `USERPRINCIPALNAME()`), `tenant_security_key`,
`cost_center_security_key`, and Boolean `allow_unallocated`. Keys are lowercase
hexadecimal UTF-8 bytes of the exact approved tenant or cost-center key. Each
allocated-center grant has a non-null center key and `allow_unallocated=false`;
an explicit grant for null-center rows has a null center key and
`allow_unallocated=true`. A null center is never a wildcard. Empty grants deny
all scoped rows. Grant ownership, principal identity, uniqueness and refresh
freshness must be independently controlled; the model cannot verify them.
In particular, validate guest and embedded identities and reject ambiguous
principal names under the deployed model's collation.

The draft `Scoped Reader` role filters both grants and usage by principal,
tenant and explicit center or null-center permission. It must be assigned and
tested for each intended reader. Power BI RLS does not restrict workspace
Admins, Members or Contributors; users must be Viewers, and direct access to
Lakehouse, OneLake, SQL endpoints and the grant source must be independently
denied. Imported grant revocations are not effective until a successful model
refresh. Neither hiding a table nor restricting a report visual is security.
Do not use the template for customer data until allowed/denied principal,
cross-tenant, null-center, refresh/revocation, and direct-data-plane tests pass
in the target environment.

The `Complete quantity` measure maps exact values to Power BI Fixed decimal and
returns blank unless the current selection has one compatible tenant, source,
series, grain, measure, unit and applicable currency/rate context, and all
selected rows have complete coverage and exact values. Encoded identity keys
help distinguish case-sensitive series, grain, measure and rate values under
simple case-insensitive comparisons. When a resource, subscription, resource
group, project or cost center is directly filtered, the measure returns blank
unless the filter resolves to one exact encoded key. Consequently, a
multi-selection of these labels can also return blank; this conservative
behavior avoids treating case-distinct labels as one group. An unfiltered
scope can include multiple resources or centers. A status filter cannot suppress missing
or inexact coverage within the remaining selection. The measure cannot prove
source deduplication, nonoverlap or valid source lineage, and a fixed-decimal
sum may overflow; test these limits. Other custom measures or direct model
queries can ignore these safeguards, so approved report design and consumer
permissions remain essential. The template omits `owner_key`; it is not a
person-level report. Coverage and exact textual quantities remain available
without treating unknown values as zero. TOM parsing alone does not validate
DAX, Power Query, RLS behavior or deployment.

In an authorized Fabric environment, install this project through your own
reviewed deployment process, then for example:

```python
from unified_ai_finops.fabric_delta import aggregate_curated_usage

# Substitute an operator-selected, already-curated Delta table and fixed version.
curated = spark.sql("SELECT * FROM analytics.curated_measures VERSION AS OF 42")
aggregates = aggregate_curated_usage(curated)
aggregates.show()
```

`show()` is only appropriate where the output is authorized to be displayed.
Alternatively, `stage_delta_aggregate` can persist an aggregate to a new
staging location. It is not a consumer-visible publication protocol. No RLS, separate
identity, cross-tenant authorization, approval, storage separation, retention,
schema migration, or access control is enforced here. It makes no claim of
FOCUS conformance, data-plane security, replay handling, or multi-table
atomicity. In particular, preserving an earlier published batch is the
responsibility of a separate, tenant-configured publication design; this
transformation cannot change one.

`publication` provides an optional Azure Blob Storage manifest pointer for an
already-approved analytics batch. It conditionally creates the pointer or
updates it using the previously read ETag, and records pinned Delta versions
for one or more table paths. A failed precondition does not overwrite the old
pointer. A network failure, server error or unusable response after a write has
an **unknown outcome**: read and reconcile the pointer before any retry.
Readers must read one manifest and use its pinned versions together. Keep those
versions available and immutable for the retention period.
`load_pinned_tables` provides a Spark reader that requires the expected table
set, schemas and exact paths from an independently trusted configuration. It
rejects path mismatches before any Spark reads, loads each pinned version and
rejects rows whose batch and input snapshot/version do not match the manifest.
An empty table has no rows from which to establish lineage, so external
validation is still required.
Path comparisons are case-sensitive and do not resolve storage aliases. Do not
derive the expected paths from the manifest being checked: these checks cannot
establish approval, restrict a principal's storage permissions, or prevent
mutation of the referenced data.

The pointer is not an approval service, publication boundary, multi-table Delta
transaction, authorization mechanism or Power BI model. It does not verify
that referenced tables exist, are complete, match the input snapshot, are
approved, or are inaccessible by other paths. OneLake shortcuts and other path
aliases can defeat lexical overlap checks. Configure and independently verify
separate storage identities, RBAC, network access and approval before any
customer data is transferred. A SQL endpoint or Power BI reader that cannot
honor the pinned manifest requires a separately designed publication path.
Only Azure public-cloud Blob endpoints are supported; no live Azure or Fabric
integration has been verified.

`curate_token_observation` prepares five separately labeled token measures from
one Foundry or OpenTelemetry observation. It preserves null versus zero,
converts timestamps to UTC dates and rejects counts that cannot fit the Spark
decimal contract. Cache and reasoning measures can be subsets of input or
output; they are not disjoint totals. Its reporting context is supplied by the
caller and does not prove identity, scope ownership, pseudonymization, approval,
deduplication, or permission to publish. Never use the helper to move customer
data without the independently enforced boundary described above.
`curate_foundry_showback` estimates and prepares separate USD retail-price
lines from the same observation and explicit meter selections. Estimation uses
50-digit half-even decimal arithmetic; conversion to `decimal(38,12)` performs
no additional rounding. Missing rates or usage remain null, and computed
amounts that cannot fit exactly are rejected. Rate snapshot and metering method
are separate grouping dimensions; callers must retain them and must not add retail
estimates to billed amounts. A finance-approved rounding policy is not yet
implemented.
`allocate_foundry_showback` additionally resolves one effective-dated cost
center before preparing estimates. Missing or conflicting assignments remain
unallocated or ambiguous, with known estimates retained. It requires a
caller-supplied reporting key for any resolved center and rejects cross-tenant
identity links. Assignment and policy approval are external; it does not post
chargebacks or establish that a principal is authorized.
`curate_m365_user_credit` prepares one user-credit measure in its native unit,
rejecting negative and inexact `decimal(38,12)` quantities. It cannot verify
that a reporting key represents the source user and cannot establish approval
or consent. User reports must not be added to overlapping group or service
reports.
`allocate_m365_user_credit` optionally assigns a daily user-credit record only
when the approved effective-dated mappings resolve to the same center for the
entire UTC day. Gaps remain unallocated; conflicts or a mid-day center change
remain ambiguous, rather than splitting a daily amount. This requires
independently verified UTC-day semantics and identity, assignment and reporting
key approval. It does not establish authorization or prove source completeness.

`allocate_github_feed` can allocate a complete daily enterprise feed filtered
to one GitHub cost-center UUID using `GitHubCostCenterAssignment`. Assignments
are qualified by enterprise and UUID, effective over whole reporting days with
an exclusive end, and require explicit external approval. The lowest numeric
priority wins; a tie is ambiguous. Unfiltered or unmapped feeds remain
unallocated. The collector requires every page to confirm the filtered center;
the helper revalidates the feed's retained rows but cannot independently
authenticate their provenance or prove source completeness. Callers must
separately establish mapping authority, nonoverlap with other feeds, the
reporting tenant key and permission to publish. Currency is included only when
independently verified; GitHub reported amounts are not invoice reconciliation.
The helper requires explicitly approved series keys for each distinct
`(product, sku, model, unitType)` tuple and rejects repeated tuples or reuse of
a series key within one feed. Callers must also ensure those series remain
distinct across feeds and days, and keep overlapping feed scopes separate.
`parse_github_cost_center_proposals` imports these mappings from a bounded CSV
as unapproved proposals only. It rejects an approval column rather than
trusting the file to authorize itself. External approval and storage controls
remain mandatory.
`curate_github_report_row` prepares separate gross, discount and net quantities
and, for AI-credit reports, separately labeled token fields. Historically
incomplete token values stay null; keep the source coverage status separately.
It never assigns an individual owner or invents a currency. Reported gross,
discount and net amounts are included only when the caller supplies an
independently verified currency; otherwise retain amount coverage separately.
These reported amounts are not verified invoices. The caller must supply a distinct
`series_key` for each feed, report, SKU and model combination, verify the
requested report period and scope, and keep overlapping quantities and token
categories separate.

## Verification and limitations

Run `python -m pytest tests/test_fabric_delta.py` in an existing PySpark-enabled
environment. Tests use local Spark DataFrames and synthetic data; they skip
explicitly if PySpark is unavailable. They cover null versus zero and coverage,
source/series/unit/currency separation, invalid values, and schema rejection.
The project does not add Spark or Delta dependencies.

The synthetic DataFrame cases passed locally with PySpark 3.5.7 and Java 17
using temporary, session-local tooling. This is not a Fabric runtime test:
Fabric Runtime 1.3 documents Spark 3.5, Java 11 and Python 3.11. The package
supports Python 3.11, but the complete combination must still be verified in
the intended Fabric environment. The test
suite includes a local ANSI-disabled decimal-overflow case. Run it with the
intended runtime before relying on the artifact.

The synthetic Delta staging test also passed locally with Delta Lake 3.2.1:
it reads an earlier pinned table version, writes a new aggregate table, and
rejects an attempt to reuse the output path. The Python and JVM dependencies
were temporary test tooling and are not project dependencies.

No Fabric tenant, OneLake permissions, distributed execution, table permissions,
concurrency, publication/recovery, or Power BI RLS is verified by local tests.
Tenant owners must separately test all security boundaries and publication
mechanisms.

## Local microbenchmark

Before the owner and scope dimensions were added, on 2026-12-28,
`benchmarks/spark_aggregation.py` ran on local Spark 3.5.7,
Java 17, Python 3.12 and one Spark worker thread. It grouped a generated range
across two synthetic tenants and sources into two groups: 100,000 rows took
2.344 seconds; the subsequent, warmed 1,000,000-row run took 1.447 seconds.
The timer excludes Spark startup. This simple in-memory aggregation does not
measure API ingestion, storage I/O, Delta writes, Fabric capacity, replay,
attribution, or a full Gold publication. It is not the plan's performance
qualification or evidence of a production SLA.

With an existing compatible local Spark installation, reproduce it from the
project directory using `python benchmarks/spark_aggregation.py`.
