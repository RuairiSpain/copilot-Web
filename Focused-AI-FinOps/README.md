# Unified AI FinOps

Planning and early implementation for a customer-deployed, Fabric-based AI usage and showback accelerator. The Python package contains initial normalization, attribution and retail-rate matching primitives and read-only source adapters. It is not an end-to-end application or production-ready deployment.

1. [Product requirements](docs/01-PRD.md)
2. [Architecture](docs/02-ARCHITECTURE.md)
3. [Implementation and acceptance plan](docs/03-IMPLEMENTATION-PLAN.md)
4. [FOCUS mapping evidence and limitations](docs/04-FOCUS-EVIDENCE.md)
5. [Curated Fabric Spark transformation](docs/05-FABRIC-SNAPSHOT-VERTICAL-SLICE.md)

The planned MVP will collect authorized Foundry diagnostics and OpenTelemetry usage, GitHub Copilot usage and billing reports, and optionally Microsoft 365 Copilot credit reports. It will normalize token semantics, consolidate approved sources across projects and tenants, attribute usage where evidence permits, and produce Fabric analytics and estimated retail-rate showback.

FinOps Toolkit, Azure billing exports, contracted price sheets, Agent 365 and AI Gateway are not MVP dependencies. Azure actual billed costs and invoice reconciliation are unavailable without an independently authorized future financial feed. M365 Cost Management is a disabled-by-default experimental beta integration.

FOCUS 1.3, 1.4 and 1.5 are versioned mapping and validation targets, not claims that operational telemetry is a conformant billing dataset. Financial and operational facts remain distinct.

## Current implementation and limits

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

Foundry's optional bounded window helper splits incomplete query results and retries transient failures without returning partial batches. A separate scope helper can collect multiple explicitly configured tenant/workspace partitions independently and rejects duplicate resource IDs. The GitHub feed collector validates its configuration first, conservatively rejecting overlapping enterprise and organization reports of the same kind even across potentially unrelated organizations. These are in-memory primitives, not authorization or a durable or scalable ingestion service. Retail showback requires callers to supply the applicable meter mode, SKU for each category and rate snapshot; incomplete inputs remain explicitly unpriced. Calculations use 50-digit decimal precision with half-even rounding, not invoice-currency rounding. A FOCUS evidence registry identifies conditional candidates but neither projects financial records nor validates conformance.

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
For bounded local use, it can also commit an opaque artifact of at most 16 MiB
and its snapshot metadata in one SQLite transaction, with byte-for-byte replay
checks; a version 1 ledger is migrated on open. The caller must validate the
payload, source completeness and row count. The database is not encrypted by
this code and requires a local filesystem with reliable SQLite locking and
durable writes. Protect it as collection-boundary data, including its backups.
It does not authenticate approvals, deduplicate individual events, coordinate
multiple machines, or publish to Fabric. It must not be used as an authorization
control, and is not a scalable cloud storage service.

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
