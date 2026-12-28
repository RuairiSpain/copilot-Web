# Unified AI FinOps

Planning and early implementation for a customer-deployed, Fabric-based AI usage and showback accelerator. The Python package contains initial normalization, attribution and retail-rate matching primitives and read-only source adapters. It is not an end-to-end application or production-ready deployment.

1. [Product requirements](docs/01-PRD.md)
2. [Architecture](docs/02-ARCHITECTURE.md)
3. [Implementation and acceptance plan](docs/03-IMPLEMENTATION-PLAN.md)
4. [FOCUS mapping evidence and limitations](docs/04-FOCUS-EVIDENCE.md)
5. [Curated Fabric Spark transformation](docs/05-FABRIC-SNAPSHOT-VERTICAL-SLICE.md)

The planned MVP will collect authorized Foundry diagnostics and OpenTelemetry usage, GitHub Copilot usage and billing reports, and optionally Microsoft 365 Copilot credit reports. It will normalize token semantics, consolidate approved sources across projects and tenants, attribute usage where evidence permits, and produce Fabric analytics and estimated retail-rate showback.

FinOps Toolkit, Azure billing exports, contracted price sheets, Agent 365 and AI Gateway are not MVP dependencies. Azure actual billed costs and end-to-end invoice reconciliation require an independently authorized financial feed and invoice evidence. M365 Cost Management is a disabled-by-default experimental beta integration.

FOCUS 1.3, 1.4 and 1.5 are versioned mapping and validation targets, not claims that operational telemetry is a conformant billing dataset. Financial and operational facts remain distinct.

## Current implementation and limits

The experimental `transfer_approved_artifact` copies one bounded,
ETag- and digest-matched curated JSON artifact only when a separately stored
approval record matches the requested source, destination and validity
interval. It treats the artifact as opaque bytes and does not validate JSON,
authenticate the authority, validate data minimization,
enforce immutable storage or publish Delta tables. The required independent
RBAC, locked policies, networking and revocation controls are not deployed.
`reconcile_approved_artifact` can compare existing destination bytes with the
current approval record without writing, even after expiry; it does not prove
the writer, timing or authorization of the transfer.
`stage_approved_jsonl` can stage one separately approved, immutable artifact
containing strict curated JSON Lines into a new Delta table for the existing
aggregate path; `stage_approved_jsonl_batch` can stage up to 1,000 such files
together. These helpers do not establish approval, immutability, authorization,
lineage or semantic nonoverlap. They do not deduplicate: distinct source events
may legitimately share all reporting dimensions, and source event IDs are
intentionally absent from the curated projection. Use
`curate_token_observations` to collapse exact replays and quarantine conflicting
records by externally verified source-native identity before projecting; use
its `deduplication.observations` for other projections such as estimates.
Ensure other source types are likewise deduplicated at their native grain.
These helpers make no throughput guarantee.
See the [architecture](docs/02-ARCHITECTURE.md#experimental-approval-bound-artifact-transfer).

`compare_invoices` compares separately supplied invoice totals and financial
charges using exact decimal arithmetic and keys containing a financial-source
namespace, billing account, issuer, invoice and currency. The caller must
consistently assign a provider- and billing-scope-qualified source namespace,
without duplicating invoices shared across tenants. Missing amounts and
unmatched invoices or charges remain explicit; `supplied_amounts_equal`
establishes only numerical equality of the supplied rows, not their
completeness, authenticity or FOCUS conformance. `known_charge_subtotal`
contains only known charge amounts and must not be interpreted as a complete
total when `missing_count` is nonzero.
Inputs are limited to 100,000 invoices and 100,000 charges per call, with at
most 26 integer and 12 fractional digits per amount. Callers must verify the
independently obtained financial records, comparable scope and currencies,
duplicate handling across feeds, and invoice semantics. The function provides
no financial feed, invoice-detail-level checks, tolerance policy, approval,
storage or publication. Currency codes are checked for three uppercase letters,
not against an ISO registry; different currencies remain separate unmatched
records rather than an inferred currency error. Keys compare exactly, without
Unicode normalization or case folding. Never pass operational estimates as billed charges.
Optional `parse_invoice_totals_csv` and `parse_billed_charges_csv` import
unverified customer-supplied CSVs with exact column names: both require
`financial_source,billing_account_id,invoice_issuer,invoice_id,currency`,
followed by `amount` for invoices or `charge_id,amount` for charges. An empty
charge amount is missing, never zero; invoice amounts are required. Amounts
must use plain decimal notation. Each CSV is limited to 1 MB and 10,000 rows.
Parsing does not verify origin, authority, completeness or accounting treatment.

The package includes scoped Foundry `RequestResponse` and optional
`AzureOpenAIRequestUsage` Log Analytics queries, daily GitHub billing report
reads, explicitly enabled M365 beta user-credit reads, public Azure retail-price
snapshot reads, source-specific token normalization including Anthropic
streaming and OpenTelemetry 1.27, 1.30, 1.31 and 1.32 span input/output counts,
effective-dated cost-center lookup and matching a supplied retail-rate snapshot.
The detailed Foundry query preserves documented token arrays as-is. A separate
conservative rule normalizes only single-element arrays from one context
category; it never sums array elements. The adapters accept caller-supplied
bearer tokens; they are not yet integrated with tenant identity, policy approval
or an orchestration service. They have not been verified against live customer
tenants. No token, prompt or customer data is supplied in the repository.

An optional, separately enabled Graph directory lookup reads the current
[`employeeOrgData.costCenter`](https://learn.microsoft.com/en-us/graph/api/resources/employeeorgdata?view=graph-rest-1.0)
for an explicitly selected user. It provides
current metadata only, not an approved assignment or historical attribution;
directory permissions and person-level authorization must be enforced
independently.

`parse_entra_cost_center_proposals` accepts CSV columns `tenant_id`,
`identity_kind`, `subject_id`, `cost_center`, `effective_from`, `effective_to`,
`priority`, and `rule_id`. It accepts tenant-qualified Entra user,
service-principal and agent-object UUIDs and returns **unapproved** proposals; it is not an approval
mechanism, and unapproved proposals are not used for attribution.
For `user`, `subject_id` is the tenant-local Entra user object ID; for
`application`, it is the tenant-local **service principal object ID**, not the
application/client ID. For `agent`, it is the tenant-local Entra agent identity
object ID, not an agent name or client ID. These use distinct namespaces to
prevent false joins; a caller ID is classified only with independently verified,
time-valid identity evidence. The resolver does not verify that evidence.
[Entra agent identity object IDs](https://learn.microsoft.com/en-us/entra/agent-id/agent-identities)
are distinct from OAuth client IDs.

GitHub daily responses must explicitly confirm the requested scope and the year, month and day in `timePeriod`; responses that omit any part are rejected rather than treated as daily usage. GitHub's published schema marks month and day optional, so tenant compatibility must be verified before use. Enterprise feeds may filter by a cost-center UUID when GitHub confirms the same ID in the response; the special `none` filter is not yet supported. An all-centers feed cannot be combined with filtered feeds for the same enterprise, report and time. GitHub reports earlier than December 1, 2026 have potentially incomplete token counts; these are suppressed and labeled incomplete while billing fields remain available. The OpenTelemetry GenAI span conventions are experimental or in development ([1.27](https://github.com/open-telemetry/semantic-conventions/blob/v1.27.0/docs/gen-ai/gen-ai-spans.md), [1.30](https://github.com/open-telemetry/semantic-conventions/blob/v1.30.0/docs/gen-ai/gen-ai-spans.md), [1.31](https://github.com/open-telemetry/semantic-conventions/blob/v1.31.0/docs/gen-ai/gen-ai-spans.md), [1.32](https://github.com/open-telemetry/semantic-conventions/blob/v1.32.0/docs/gen-ai/gen-ai-spans.md)); the normalizer rejects other schema versions instead of guessing their semantics.

Foundry's optional bounded window helper splits incomplete query results and retries transient failures without returning partial batches. Its collectors reject windows that have not ended before requesting data; this does not establish that late-arriving logs are complete. A separate scope helper can collect multiple explicitly configured tenant/workspace partitions independently and rejects duplicate resource IDs. The GitHub feed collector rejects unfinished UTC days before requesting credentials or data and validates its configuration first, conservatively rejecting overlapping enterprise and organization reports of the same kind even across potentially unrelated organizations. These are in-memory primitives, not authorization or a durable or scalable ingestion service. Retail showback requires callers to supply the applicable meter mode, SKU for each category and rate snapshot; incomplete inputs remain explicitly unpriced. Calculations use 50-digit decimal precision with half-even rounding, not invoice-currency rounding. A FOCUS evidence registry identifies conditional candidates but neither projects financial records nor validates conformance.

Foundry scope collection runs sequentially by default. An optional
`max_parallel_tenants` from 1 to 8 runs different tenant groups concurrently,
while serializing scopes within each tenant and returning results in input
order. Callbacks must be thread-safe when concurrency is enabled. This is a
per-process limit, not a distributed quota, scheduler or throughput guarantee;
other processes and consumers must be coordinated independently.

`run_collection_batch` connects caller-provided Foundry, GitHub or M365
collection callbacks to cloud snapshot persistence for at most 1,000 distinct
source partitions per call. It defaults to one worker and allows up to eight;
results retain input order. It validates each returned source, partition and
window before storing; incomplete results never advance a checkpoint.
Outcomes distinguish completion, replay, denial, incomplete or invalid results,
missing state, rejected requests, conflicts and failures requiring
reconciliation. Failed outcomes preserve a source-provided `retry_after`
duration when a transient collector or source wrapper provides one. A storage
exception after a PUT attempt requires reconciliation even if the request may
not have succeeded. Invalid stored checkpoints, initialization markers or
referenced source evidence also require independent reconciliation before a
partition can advance; invalid new jobs remain rejected.
The caller supplies stable artifact IDs, source configuration, authorization,
separate storage credentials and source-specific consent, including Graph
opt-in. Storage retention and access controls must be independently enforced.
Callbacks run on worker threads and callbacks and transports must be
thread-safe when parallelism is enabled. `initialize` supplies an explicit
initial boundary when the checkpoint is absent; it does not force
reinitialization when the checkpoint already exists.
The runner is process-local: it does not schedule jobs, enforce tenant-wide
quotas, recover earlier corrections or late arrivals, or establish source
completeness. Unexpected exceptions surface in `CollectionBatchError`, whose
`outcomes` retain completed results and whose `failures` contain the job, error
type and whether a PUT was attempted. Error messages and traceback contents are
not retained there. Reconcile any failed job that attempted a write before
retrying.

Foundry collection can opt in per scope to retain the observed Entra caller
object ID for separately authorized attribution. The caller must keep the
identifier within the collection boundary. It does not by itself identify a user rather than a
service principal, prove an agent's human caller, or grant permission to publish
person-level data. The opt-in flag is not an authorization control.

The optional detailed Foundry category retains short- and long-context token
arrays and nulls. `normalize_foundry_detailed` accepts only single-element
arrays with at most one populated context and reads the documented prompt and
generated token fields; cache/TTL values remain unnormalized. Empty or
multi-element arrays and mixed short/long contexts are rejected rather than
summed. Its rule ID distinguishes short, long and unknown context; callers must
also keep those contexts and this category separate in their reporting series.
The supplied attempt ID must be independently verified and category-qualified;
a correlation ID alone is not proof of a unique request.
Query the same resource in separate calls when both diagnostic categories are
needed; their usage can overlap with each other and with OTel. The detailed
category does not collect caller IDs. Its fields follow the
[Foundry diagnostic logging documentation](https://learn.microsoft.com/en-us/azure/foundry/how-to/diagnostic-logging);
live schema compatibility remains unverified.

GitHub, Graph and public retail-price pagination use bounded transient retries
and reject batches that exceed their page or in-memory row limits. Long server-requested retry
intervals are surfaced to the caller rather than waited out; the pagination
helpers provide no per-page resume checkpoint or durable scheduler.

Retail snapshot rows can be bound to rates only through explicit meter, SKU,
unit and interval selections; ambiguous or tiered matches are rejected. The
caller must verify model-to-meter semantics and the selected interval. This is
not automatic SKU discovery or evidence of invoiced cost.
GitHub report amounts are included in curated measures only when the caller
supplies an independently verified currency; they are not invoice reconciliation.
An optional GitHub allocation helper maps a confirmed enterprise cost-center
UUID to one externally approved, effective-dated reporting key. Unfiltered,
unmapped and conflicting feeds are never attributed by name; this is not an
approval or tenant-authorization service.
`parse_github_cost_center_proposals` imports CSV columns `enterprise`,
`cost_center_id`, `reporting_center_key`, `effective_from`, `effective_to`,
`priority`, and `rule_id`. Dates use `YYYY-MM-DD` and the end date is exclusive.
Imported mappings are always unapproved; a separate authority must verify and
approve them before use.

An optional local SQLite snapshot ledger records complete, externally persisted
artifacts with replay and revision checks. It can calculate the contiguous end
of recorded windows from a supplied boundary, stopping at gaps. This is not
proof that the source returned complete data or that late data will not arrive.
Source snapshots and cloud checkpoints reject windows ending in the future;
Foundry, GitHub and M365 paths also require an already completed UTC reporting
period when the source reports on daily intervals.
For bounded local use, it can also commit an opaque artifact of at most 16 MiB
and its snapshot metadata in one SQLite transaction, with byte-for-byte replay
checks; a version 1 ledger is migrated on open. The caller must validate the
payload, source completeness and row count. The database is not encrypted by
this code and requires a local filesystem with reliable SQLite locking and
durable writes. Protect it as collection-boundary data, including its backups.
It does not authenticate approvals, deduplicate individual events, coordinate
multiple machines, or publish to Fabric. It must not be used as an authorization
control, and is not a scalable cloud storage service.

`read_cloud_checkpoint` and `advance_cloud_checkpoint` provide an experimental
Azure Blob conditional pointer per source and partition. Independent workers use an ETag compare-and-swap to
advance contiguous windows, and an exact replay of the most recently recorded
snapshot avoids a second write. A missing checkpoint fails unless the caller
explicitly supplies the expected initial boundary; this caller input does not
authorize initialization or prevent reinitialization after deletion when using
the low-level checkpoint function directly. An unknown
write outcome must be reconciled before progressing. Retrying the same snapshot
recognizes it only if the pointer has not subsequently advanced; otherwise
recovery needs an external audit trail. If the first write did not happen,
retrying initialization also requires the expected initial boundary. Concurrent
updates may require a fresh read and explicit conflict handling. A replay confirms only what was observed at
read time. Neither the pointer nor its initialization marker detects an
authorized rollback to an older checkpoint; protect and audit mutable state.
The caller must independently verify a complete result, initial boundary,
authorized scope, and durable immutable artifact before advancing. The pointer
is mutable and does not provide a lease, a scheduler, artifact transaction,
historical deduplication, corrections to earlier windows, late-data handling,
exactly-once ingestion, or an approval or security boundary. Protect metadata
against unauthorized updates and deletion, use a separate mutable checkpoint
container rather than the immutable evidence container, and independently
retain and audit artifacts. The Blob behavior and isolation have not been
verified against an Azure tenant.

For bounded local correction workflows, `read_recovery_range` selects the
latest recorded revision of each exactly contiguous Foundry, GitHub or M365
window in one SQLite read transaction and revalidates the stored source
envelopes against snapshot metadata. Missing windows, partial boundaries,
missing artifacts and inconsistent records fail closed. A range is limited
to 1,000 windows and 64 MiB of stored artifact bytes. Recompute the entire
selected range; never add a correction to its prior revision. Decoded objects
can require substantially more memory than the serialized bytes; there is no
separate decoded-memory cap, so use smaller ranges where needed. Missing
artifacts raise `KeyError`; invalid ranges or artifacts raise `ValueError`.
The returned
view can become stale as soon as the read transaction ends, and it does not
deduplicate events or prove completeness, authorization, approval or
immutability. Coordinate subsequent revisions and publication independently.
This is not cloud late-data recovery.

`store_cloud_snapshot` connects validated complete Foundry, GitHub or M365
results to Azure Blob evidence and the conditional checkpoint. It creates a
bounded source envelope before advancing the checkpoint; an existing artifact
is accepted only when its bytes match. A replay of an existing checkpoint
requires the artifact to exist and never recreates missing evidence.
`read_cloud_source_snapshot` rereads
and revalidates the envelope against the caller's checkpoint metadata.
Separate caller-supplied evidence and checkpoint tokens are supported. Failed,
denied and incomplete results are rejected, but a `complete` result remains a
caller certification, not proof that the provider returned every record.

Before any real data, an independent administrator must verify and lock the
approved evidence retention policy, configure appropriate read/create access
for replay, and protect the distinct mutable checkpoint container. This code
does not check the lock, establish those permissions or prove artifact
authenticity. The source-store helper creates a one-time marker in evidence
before initializing a checkpoint; an existing marker with a missing checkpoint
fails closed. An existing checkpoint without its valid marker also fails
closed, including checkpoints created with the lower-level function; these
require independent migration and recovery. Marker protection depends on the
independently locked retention policy; retain markers at least as long as
their checkpoint histories and prevent lifecycle deletion during that period.
Retain referenced artifacts for the approved recovery and audit period as well.
A failed checkpoint can leave a retained orphan artifact. Retry an
ambiguous artifact write with the same artifact ID and identical payload, but
if initialization reaches its marker without a checkpoint, independent
operator investigation and recovery are required. Do not automatically retry
`CloudInitializationUncertain`, remove the marker or use the lower-level
checkpoint function to bypass recovery.
`read_cloud_source_snapshot` validates structure and metadata, not
tamper resistance: a writer able to replace data could substitute content with
matching metadata. Evidence can contain sensitive person or resource IDs and
must remain inside the collection boundary. No live Blob or source integration
has been verified.

For an uncertain initialization, stop and isolate all writers for that
partition. An independent storage and data owner must verify the container and
permissions, inspect the retained marker, evidence and authoritative audit
records, and determine the last proven contiguous completed window. Only an
authorized administrator may reconstruct the checkpoint using a separately
reviewed, conditional recovery procedure and record the decision in an
independently protected audit trail. The marker alone cannot distinguish a
lost write response from a deleted checkpoint; if the correct boundary cannot
be proven, keep the partition unavailable. Automated repair is not provided.

The local ledger also records scoped `complete`, `denied`, `incomplete`, and
`failed` attempts. A complete outcome and its inline snapshot can be committed
in one transaction; failed outcomes do not advance snapshot checkpoints.
`record_foundry_outcome`, `record_github_outcome`, and `record_m365_outcome`
connect validated result envelopes to this ledger. A scope with a failed latest
attempt and a prior success is marked `stale`, not zero. Outcomes are ordered
by local recording order, not source time; `available` means only that the
latest recorded attempt completed and is not proof of freshness or continuous
coverage. Callers must record failures explicitly and inspect their windows.
Ledger versions 1 and 2 migrate to version 3 on open. This local status is
caller-certified, is not distributed coordination or an approval decision,
and must not be used as evidence that data is authorized for publication.

`record_foundry_scope` connects a complete Foundry scope result to that local
ledger. It rechecks the allowlisted row schema, resource, category and time
window, stores a versioned JSON envelope and advances the local snapshot only
with the artifact transaction. Its deterministic partition includes tenant,
workspace, resource set, category and caller-ID selection; changing any of
these starts a different partition. It does not authenticate the result or
prove that a successful response was complete. Protect the database and do not
transfer its contents to Fabric until the independent security boundary exists.
`read_foundry_scope` revalidates the stored envelope against its snapshot
metadata before returning it.

`record_github_feed` similarly stores complete daily GitHub feed results, and
`read_github_feed` revalidates them while restoring decimal values without
floating-point conversion. The partition identifies the GitHub scope, report
and optional GitHub cost center; it does not invent an Entra tenant association.
Overlapping feeds collected in separate calls still require independent
configuration checks and must not be summed. The stored feed metadata is not
proof that GitHub authorized the collection or returned complete data. The
reader checks that the feed, day and row count agree with the ledger.

For the opt-in Graph beta user-credit report,
`collect_and_record_m365_user_credits` records a daily snapshot only after all
pages have been collected; its reader preserves decimal quantities. The supplied
tenant and enablement flags are not proof of tenant consent or authorization.
Snapshot validation requires UUID-form user IDs and nonnegative integer session
counts, but does not verify that those users belong to the supplied tenant.
These snapshots contain user identifiers and must stay in the separately
protected collection boundary; the current local store does not provide it.
All three snapshot paths preserve source rows rather than deduplicating within
or across reports. Snapshot replay checks alone do not make those rows safe to
sum; source-specific overlap and identity evidence remain necessary.

An optional Azure Blob manifest primitive supports conditional updates of a
pointer to pinned analytics-table versions. It does not verify table contents,
approve or transfer data, enforce storage isolation, or make Power BI readers
honor the pointer. Azure integration has not been tested live.

An independent replay-filter primitive collapses exact observation replays only
when callers have verified that the source-native ID uniquely identifies an
attempt and consistently canonicalized its scope and ID. Conflicting records
for a key are returned separately, not automatically revised;
different sources are never merged. A separate bounded local SQLite replay store
persists distinct variants and quarantines an entire key when a later conflict
arrives. Its consistent snapshots include a generation, but publication must
be independently coordinated: a generation check alone cannot prevent a later
conflict from invalidating previously published totals. Recompute affected
outputs rather than adding incremental totals. Neither helper verifies IDs,
enforces authorization or coordinates distributed writers. Protect the local
database as collection-boundary data; it contains the original identifiers.

An experimental Spark transformation groups already-curated measures by tenant, resource, optional subscription, resource group and project, one externally resolved owner, cost center, date, source and unit, retaining missing-value coverage. It can stage an aggregate Delta table from a pinned curated snapshot, but does not publish it or enforce authorization. Scope associations, owner attribution and owner-key privacy controls remain external.

An additional staged reporting projection provides exact Power BI-compatible
fixed-decimal values only when representable without rounding, alongside
coverage and precision status. An experimental semantic-model template
provides a guarded measure and draft scope-based RLS; it has not been deployed
or security-tested. Neither is a publication boundary; see the
[reporting contract](docs/05-FABRIC-SNAPSHOT-VERTICAL-SLICE.md#power-bi-compatible-staging).

An experimental, undeployed ARM template sketches separate collection,
handoff and approved storage accounts with distinct workload identities and
an evidence-retention policy that requires a separately approved lock. It
has no private connectivity, immutable publication or independent approval
service and is not a secure operational boundary; see its
[architecture limitations](docs/02-ARCHITECTURE.md#experimental-storage-isolation-template).

There is **no implemented secure publication boundary, storage deployment, Fabric ingestion, validated Power BI model, FOCUS validator, automatic retail SKU mapping or production report**. Do not use these primitives to transfer or publish customer data until the separately authenticated and authorized boundary described in the architecture is implemented and independently validated.

For local synthetic checks, run `uv sync` and `uv run pytest` from this directory;
Spark/Delta tests are skipped when their optional tools are absent. CI includes a
separate local Spark/Delta job using Java 17 and Python 3.11. That job downloads
Delta's JVM dependencies and does not exercise a Fabric workspace.
