# Java Discover IQ product requirements and delivery design

## Status

Approved

Approved by @RuairiSpain on 2026-12-31.

## Problem

The supplied product brief requests an independently verifiable inventory of
Java runtimes, applications, repositories, historical usage, and discovery
gaps across heterogeneous environments. It identifies fragmented evidence
and incomplete coverage as the product problem, with requirements that the
solution not require commercial services, permanent endpoint agents, cloud
connectivity, or AI consumption. No separate product ticket or repository
requirements document was supplied; this design treats the user's brief as
the requirements source and does not claim existing tools have been fully
validated.

## Goals

- Define a vendor-neutral Java discovery product spanning endpoints,
  applications, repositories, logs, containers, and customer-supplied
  inventory sources.
- Make evidence provenance, observation time, scan scope, confidence, and
  coverage gaps visible so that "not detected" is not reported as "not
  present."
- Deliver an offline-capable, local-discovery MVP before central services,
  connectors, continuous discovery, or MSP features.
- Keep runtime identification separate from licensing interpretation; report
  potential exposure and supporting evidence, not legal conclusions.
- Specify a hybrid implementation direction: a portable Go collector and a
  Python/Pydantic orchestration and intelligence layer.
- Evaluate JFind, Syft, and other candidate integrations behind explicit
  functional, security, maintenance, and license gates.
- Create `Java Discovery IQ/PRD.md` and
  `Java Discovery IQ/IMPLEMENTATION_PLAN.md` as the user-facing product
  artifacts.

## Non-goals

- Implementing product code, adding dependencies, or provisioning cloud
  infrastructure in this task.
- Replacing customer endpoint-management, security, SIEM, repository, or
  container-scanning products.
- Building multi-customer Managed Service Provider (MSP) workflows in the
  MVP.
- Automatically uninstalling or changing Java installations.
- Determining legal entitlement or providing legal advice.
- Requiring a Microsoft, Oracle, or other vendor cloud, commercial API, or AI
  model.
- Retaining source code or raw logs as a default discovery behavior.

## Current state

- Repository contributor guidance describes Copilot Web as a Next.js app and
  lists its separate subprojects (`AGENTS.md:3-5`). This is a greenfield
  product-definition effort; no existing application behavior or Java
  discovery API is being changed.
- The repository design standard requires current-state references,
  explicit proposed structures/interfaces, alternatives, a change list, and
  testable acceptance criteria (`docs/egm/design-standard.md:11-21`).
- The separate HVE Audit subproject provides reusable examples of strict
  Pydantic validation (`hve-audit/src/hve_audit/models.py:14-20`) and
  deterministic JSON/transactional SQLite operations
  (`hve-audit/src/hve_audit/storage.py:52-60,336-398`). Discover IQ may follow
  these generic safety patterns but will define its own schemas and storage.
- The requirements source is the user-provided task brief; it is not an
  existing repository file. Candidate-product capabilities cited below were
  checked against primary sources on 2026-12-31 and remain evaluation inputs,
  not product dependencies.

## Proposed design

### Product components

1. **Collector** — portable Go executable that performs bounded, read-only
   local discovery and emits a versioned evidence bundle. Remote execution is
   an optional distribution method, not a permanent agent.
2. **Connectors** — optional importers for customer-managed inventory,
   security, repository, container, Kubernetes, and log sources. Connector
   failure is recorded as an explicit gap; it does not silently produce an
   empty successful result.
3. **Hub and orchestration** — Python/Pydantic CLI and services that validate
   bundles, coordinate scans, and write an MVP SQLite inventory. A future
   deployment may use a central API and PostgreSQL without changing the
   evidence contract.
4. **Intelligence** — deterministic, versioned rules for distribution
   identification, application/repository correlation, confidence, and
   coverage. Licensing rules remain a separate rule family and release
   artifact.
5. **Console and reporting** — initial CLI summaries and JSON/HTML/CSV exports;
   a local dashboard and multi-customer console are later phases.

### Positioning and integrations

Position Discover IQ as a vendor-neutral inventory/evidence layer that feeds
customer-selected assessment and modernization tools, rather than as a
replacement for code-modernization products. Microsoft and GitHub products
named in the supplied brief are optional evidence-source or downstream
integration candidates, not dependencies. Any product-specific capability,
API, licensing, or retention statement in the PRD must be verified against
current primary documentation before publication.

### Discovery and evidence contract

Every observation must identify its source, target asset, collection time,
collector/tool version, scan configuration, evidence type, and confidence.
The product must distinguish at least:

- installed runtime from observed process execution;
- current observation from historical/log-derived observation;
- runtime from build dependency and stored artifact;
- host/container image from running container;
- identified distribution from unknown or conflicting vendor evidence;
- complete scan with no finding from failed, partial, or unsupported scan.

#### Versioned evidence contract

The Go collector and Python orchestrator MUST implement the same strict
`EvidenceBundleV1` JSON contract. Timestamps are RFC 3339 UTC; unknown fields,
duplicate JSON object keys, non-finite numbers, and invalid enum values are
rejected. Models forbid extra fields. The first MVP accepts version 1 only.
Starting with the first schema change, importers support the current and
immediately previous version; unsupported versions fail explicitly.

```text
EvidenceBundleV1 {
  schema_version: integer (= 1),
  run_id: UUIDv4,
  created_at: RFC3339-UTC timestamp,
  collector: { name: string, version: string },
  config_sha256: 64-character lowercase hex,
  target: {
    asset_id: UUIDv4, hostname: string | null,
    os_family: windows | linux | macos | unknown,
    os_version: string | null
  },
  observations: ObservationV1[],
  outcomes: ScanOutcomeV1[]
}

ObservationV1 {
  observation_id: UUID,
  kind: runtime_installation | runtime_process | application |
        repository | build_artifact | historical_execution | container,
  observed_at: RFC3339-UTC timestamp,
  source: filesystem | process_table | package_db | service_config |
          repository_file | log_file | imported_inventory,
  confidence: high | medium | low | conflicting,
  attributes: map<string, string | integer | boolean | null>,
  evidence_refs: EvidenceReferenceV1[]
}

EvidenceReferenceV1 {
  evidence_type: filesystem_file | process_metadata | package_record |
                 service_configuration | repository_manifest |
                 log_signature | imported_inventory | container_metadata,
  locator: root-relative, redacted path or logical source identifier,
  sha256: 64-character lowercase hex,
  line_number: positive integer | null
}

ScanOutcomeV1 {
  outcome_id: UUIDv4,
  scope_id: string,
  status: complete | partial | failed | skipped | unsupported,
  gap_code: none | permission_denied | authentication_failed |
            network_unavailable | source_unavailable | unsupported_os |
            filesystem_denied | timeout | repository_inaccessible |
            retention_exceeded | registry_unavailable | vendor_unknown |
            ownership_unknown | conflicting_observations |
            resource_limit | malformed_input,
  started_at: RFC3339-UTC timestamp,
  completed_at: RFC3339-UTC timestamp,
  item_count: non-negative integer,
  error_summary: sanitized string | null
}
```

`scope_id` is a stable non-path identifier (`filesystem:0`,
`repository:0`, `log:0`, `processes:0`, or `services:0`) after normalized
configured roots are sorted. `status=complete` requires `gap_code=none`;
`partial`, `failed`, `skipped`, and `unsupported` require a non-`none`
`gap_code`. `started_at` must be no later than `completed_at`.
Run status is `complete` when every required outcome is complete, `partial`
when at least one required scope completes and another does not, and `failed`
when no required scope completes.

`asset_id` is generated by the local inventory and supplied to the ephemeral
collector; raw OS machine IDs and serial numbers are not collected.
`attributes` is a scalar-only map with these kind-specific keys; unknown keys
reject the observation:

| Kind | Allowed attributes |
|---|---|
| `runtime_installation` | `executable_path: string`, `release_vendor: string|null`, `release_version: string|null`, `package_name: string|null`, `package_version: string|null`, `embedded: boolean`, `parent_application: string|null` |
| `runtime_process` | `process_id: integer>=0`, `executable_path: string`, `parent_process_id: integer>=0|null`, `started_at: RFC3339-UTC|null`; no command line or environment |
| `application` | `name: string`, `application_type: standalone_service|application_server|desktop|embedded_runtime|build_environment|scheduled_job|containerized|development_environment|unknown`, `application_version: string|null`, `framework: string|null`, `runtime_path: string|null` |
| `repository` | `root_path: root-relative string`, `provider: "local"`, `build_coordinates: string|null` |
| `build_artifact` | `path: root-relative string`, `format: jar|war|ear`, `group_id: string|null`, `artifact_id: string|null`, `version: string|null`, `sha256: lowercase SHA-256|null` |
| `historical_execution` | `signature_id: stable rule slug`, `first_seen_at: RFC3339-UTC|null`, `last_seen_at: RFC3339-UTC|null`, `occurrence_count: integer>=1` |
| `container` | `image_reference: string`, `image_digest: lowercase SHA-256|null`, `runtime_status: running|stopped|unknown` |

`runtime_process` excludes raw command lines and environment values.
`historical_execution` stores a signature identifier and source reference,
never a raw log line. Hostname is null unless the customer explicitly enables
it. Source locators are root-relative paths or logical source identifiers,
redacted to omit usernames and secrets. Relative locators use `/` separators,
may not be empty, absolute, contain `..` or NUL, or resolve outside their
configured root. The matching evidence type defines whether the hash covers a
file, package record, metadata record, or log line.

Evidence hashes cover the exact bytes of a referenced file, or the exact
matching log-line bytes with the line terminator removed. `bundle_sha256`
covers the exact imported JSON bytes, including whitespace. `config_sha256`
covers the exact UTF-8 bytes of the effective `ScanConfigV1` JSON passed to
the collector. Python merges CLI overrides, normalizes/sorts path lists, then
serializes the model in declared field order as compact UTF-8 JSON without a
trailing newline. The exact resulting bytes are passed to Go and hashed; the
collector does not reserialize configuration.

#### Scan configuration and CLI contract

`ScanConfigV1` has exactly these fields: `schema_version=1`, optional
`asset_id` (UUIDv4), `include_hostname=false`,
`filesystem_roots[]`, `repository_roots[]`, `log_files[]`,
`include_processes=true`, `include_services=true`, `limits`, and
`required_scopes[]` with values `filesystem`, `processes`, `services`,
`repositories`, and `logs`. Paths must be absolute, NUL-free, and resolve
within their configured root. Duplicate paths are normalized and
deduplicated. At least one scope must be required. Unknown fields and paths
escaping configured roots fail closed
before scanning. A valid but missing or unreadable configured source is
reported as `source_unavailable` or `permission_denied`, not as invalid
configuration. CLI flags override the
JSON config; repeated path flags replace that path list rather than append.
Otherwise the stated defaults apply. No environment-variable
configuration or credentials are read.

Field types are `schema_version: integer`, `asset_id: UUIDv4|null`,
`include_hostname: boolean`, the three path lists as `string[]`,
`include_processes/include_services: boolean`,
`limits: ScanLimitsV1`, and `required_scopes: ScopeV1[]`. A path is UTF-8,
absolute, and NUL-free; normalized roots are sorted before assigning scope
indices. By default, `required_scopes` contains every enabled scope with a
configured root, plus enabled process/service scopes.

Default filesystem roots are `C:\Program Files` and
`C:\Program Files (x86)` on Windows, and `/usr/lib/jvm`, `/usr/java`, and
`/opt` on Linux. Customers explicitly configure additional roots. Repository
and log roots default to empty. The default `required_scopes` include only
enabled scopes with configured roots; process/service scopes are required
when their corresponding boolean is true. Coverage never implies scanning
outside these paths.

The default `limits` are those listed under Resource and input limits below;
each can be lowered or raised up to its hard ceiling: bundle size 256 MiB,
observations 200,000, repository files 500,000, repository bytes 5 GiB, log
file size 64 MiB, aggregate logs 1 GiB, line size 256 KiB, path depth 128,
and run time 2 hours. `ScanLimitsV1` fields are positive integers:
`max_bundle_bytes`, `max_observations`, `max_repository_files`,
`max_repository_bytes`, `max_log_file_bytes`, `max_log_bytes`,
`max_log_line_bytes`, `max_path_depth`, and `max_runtime_seconds`. Unknown
limit names fail validation.
Roots, file lists, booleans, and limits are explicit in the config; no implicit
whole-disk or home-directory crawl is performed.

The proposed CLI commands are `discover-iq scan --config PATH`,
`discover-iq import BUNDLE`, `discover-iq report --format json|html|csv`,
and `discover-iq kb validate PATH`. Scan exit codes are 0 for complete, 2 for
partial, 3 for failed, 4 for invalid configuration/bundle, 5 for storage or
migration failure, and 130 for user cancellation. JSON output includes
`status`, `run_id`, `counts`, `outcomes`, and `issues`; `issues` contains
`code`, `scope_id`, and sanitized `message`. Each outcome status and code is
the same enum used in `ScanOutcomeV1`.

`CLIResultV1.status` is `complete | partial | failed | rejected`;
`counts` has non-negative `observations`, `installations`, `processes`,
`repositories`, and `log_signatures`; `outcomes` is `ScanOutcomeV1[]`;
`issues` is `DiscoveryIssueV1[]`. An issue has `code` (`invalid_config`,
`invalid_bundle`, `permission_denied`, `resource_limit`, `storage_failure`,
`scanner_failure`, `cancelled`), `scope_id|null`, and sanitized
`message` (maximum 1,024 characters). `DiscoveryErrorV1` has `code`,
`operation`, `target_id|null`, `retryable`, and the same sanitized message.
Invalid user input is represented as `rejected`; filesystem/SQLite errors are
typed errors and never converted to an empty result.

If no `asset_id` is supplied, the local inventory generates a cryptographic
UUIDv4 once and persists it in a singleton `app_state` row; future local runs
reuse it. A customer-supplied UUIDv4 is used as-is after validation. A
collector never derives identity from hostname, machine ID, serial number, or
network address. A restored database preserves identity; a new empty
database receives a new ID. Imported runs are attributed to the exact UUID;
host renames and OS upgrades update current asset fields while preserving
per-run OS/hostname snapshots. Customer-managed imports must assign a
different UUID to each asset. No fingerprint-based identity merge or
cross-host collision detection is attempted; a reused customer UUID merges
those records by explicit identity and is the customer's responsibility.

#### Knowledge-base and rule contract

`KnowledgeBaseV1` is strict UTF-8 JSON with `schema_version=1`, semantic
`version`, `generated_at_utc`, `distributions[]`, and `rules[]`. A distribution
has `distribution_id` (lowercase stable slug), `vendor_id`, `display_name`,
`aliases[]: string[]`, `supported_os[]: windows|linux|macos`,
`executable_names[]: string[]`, `package_names[]: string[]`,
`release_file_names[]: string[]`, `release_properties[]`,
`source_references[]`, `lifecycle_references[]`, and
`compatibility_notes[]`. A release property contains `key`, `value_pattern`,
`version_capture_group: integer|null`, and `required: boolean`. Source and
lifecycle references each contain `url`, `title`, and `evaluated_on`.
Compatibility notes contain a stable `note_id` and plain-text `summary`.
A rule has
`rule_id` (stable slug), `source_type` (`release_property | package_name |
executable_name | path | log_signature`), `match_type` (`exact | glob |
regex`), `field_name`, `pattern` (UTF-8 string, max 1,024 bytes),
`distribution_id: string|null`, `version_capture_group: integer|null`, and
`evidence_strength: direct | heuristic`. `source_references[]` contains a
primary URL, reference title, and `evaluated_on` date.

`exact` compares ASCII-folded values; non-ASCII bytes compare exactly.
`glob` uses slash-normalized paths, OS path case semantics, and `*`/`?` only;
`regex` searches with the RE2-compatible subset supported by Go and Python.
Rules with backreferences, look-around, invalid capture groups, or patterns
over 1,024 bytes fail validation in both implementations. Capture groups are
one-based and must exist. Rule IDs are unique within one knowledge-base
version.

Historical log signatures are `rules[]` with `source_type=log_signature`.
Each such rule has a stable `rule_id`, bounded line matcher, optional
timestamp layout, optional vendor/version capture group, and application
signature. `signature_id` is exactly the matching `rule_id`; timestamps are
stored only when parsed by that rule. Unknown lines are not retained. A
matching line without a recognized vendor emits an unknown-vendor outcome
with its rule/source reference, not a guessed distribution.

Licensing metadata is kept in a separate `LicensingRulesV1` file with its own
`schema_version`, semantic `version`, and `rules[]`. Each rule contains a
stable `rule_id`, optional `distribution_id`, explicit `conditions[]`,
`potential_exposure_label`, `effective_from`, `effective_to|null`,
`source_references[]`, and `reviewer_id`. It cannot alter distribution
identification or turn a runtime observation into an entitlement conclusion.

The bundle is limited to 64 MiB and 50,000 observations by default; limits are
configurable. Import validates the entire bundle before writing. A structural
or integrity error rejects the whole bundle. A valid bundle with failed
per-scope outcomes is imported as partial. A repeated `(run_id, bundle_sha256)`
returns `already_imported`; the same `run_id` with a different hash returns
`run_id_conflict`. The raw bundle is not retained by default; the database
stores its hash and normalized records.

#### Local inventory schema and behavior

SQLite schema version 1 uses `TEXT` for UUIDs, enums, and UTC timestamps;
`INTEGER` for counts and line numbers; `TEXT` JSON for attributes; and
lowercase 64-character hex `TEXT` for SHA-256 values. It contains:

- `schema_migrations(version INTEGER PRIMARY KEY, applied_at_utc TEXT NOT NULL)`;
- `app_state(key TEXT PRIMARY KEY, value TEXT NOT NULL)` for the local asset UUID;
- `assets(asset_id TEXT PRIMARY KEY, os_family TEXT NOT NULL, hostname TEXT,
  first_seen_utc TEXT NOT NULL, last_seen_utc TEXT NOT NULL)`;
- `scan_runs(run_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets
  ON DELETE RESTRICT, os_family TEXT NOT NULL, os_version TEXT, hostname TEXT,
  collector_version TEXT NOT NULL, config_sha256 TEXT NOT NULL, bundle_sha256
  TEXT NOT NULL UNIQUE, status TEXT NOT NULL, started_at_utc TEXT NOT NULL,
  completed_at_utc TEXT NOT NULL)`;
- `observations(observation_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES
  scan_runs ON DELETE CASCADE, asset_id TEXT NOT NULL REFERENCES assets ON
  DELETE RESTRICT, kind TEXT NOT NULL, observed_at_utc TEXT NOT NULL, source
  TEXT NOT NULL, confidence TEXT NOT NULL, attributes_json TEXT NOT NULL)`;
- `evidence_refs(reference_id TEXT PRIMARY KEY, observation_id TEXT NOT NULL
  REFERENCES observations ON DELETE CASCADE, evidence_type TEXT NOT NULL,
  locator TEXT NOT NULL, sha256 TEXT NOT NULL, line_number INTEGER)`;
- `scan_outcomes(outcome_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES
  scan_runs ON DELETE CASCADE, scope_id TEXT NOT NULL, status TEXT NOT NULL,
  gap_code TEXT NOT NULL, started_at_utc TEXT NOT NULL, completed_at_utc TEXT
  NOT NULL, item_count INTEGER NOT NULL, error_summary TEXT)`;
- `correlation_links(link_id TEXT PRIMARY KEY, left_id TEXT NOT NULL REFERENCES
  observations ON DELETE CASCADE, right_id TEXT NOT NULL REFERENCES
  observations ON DELETE CASCADE, relation TEXT NOT NULL, confidence TEXT NOT
  NULL, rule_id TEXT NOT NULL, knowledge_base_version TEXT NOT NULL)`;
- `knowledge_base_versions(version TEXT PRIMARY KEY, sha256 TEXT NOT NULL,
  loaded_at_utc TEXT NOT NULL)`.

`run_id`, `asset_id`, `observation_id`, `reference_id`, `outcome_id`, and
`link_id` are canonical lowercase UUID strings. Enums have SQL `CHECK`
constraints matching the JSON enums. All foreign keys are enabled. Indexes
are created on `(asset_id, observed_at_utc)`, `(run_id, kind)`,
`(scope_id, status)`, and `(left_id, right_id)`. `attributes_json` is validated
by the strict model before insert; SQLite JSON extensions are not required.
Enum `CHECK` constraints use exactly the alternatives listed in the JSON
contract. `correlation_links.relation` is one of `runs_on`, `builds`,
`packages`, `deploys`, `contains_runtime`, or `observed_in`; `(left_id,
right_id, relation)` is unique and self-links are rejected.
`scan_runs.status` is `complete | partial | failed`; `assets.os_family`,
`observations.kind/source/confidence`, `scan_outcomes.status/gap_code`, and
`evidence_refs.evidence_type` use their corresponding JSON enums. Counts have
`CHECK(value >= 0)`; line number may be null or positive; required strings
are non-empty. `(run_id, scope_id)` is unique.

All timestamps are UTC. Foreign keys are enabled. Each bundle import is one
`BEGIN IMMEDIATE` transaction; validation happens before the transaction,
and any database error rolls back the full import. The importer never merges
two different bundles with the same run ID. Local scans produce partial
results rather than discarding successful scopes when another scope fails.
No automatic rescan occurs after a failure; the CLI returns a non-zero status
for a failed run and a distinct partial status for incomplete coverage.
The collector returns a bundle with explicit failed outcomes when it can
complete the scan operation despite every scope failing. It returns a typed
`DiscoveryErrorV1` only when config validation, initialization, or the scan
operation itself cannot produce a bundle.

#### Classification and correlation rules

- Deduplicate runtime paths by OS file identity when available; otherwise use
  normalized real path plus release version. Do not follow symlinks outside
  the explicitly configured scan root.
- Identify vendor/version from exact release metadata and package metadata
  before path/name heuristics. Two agreeing independent direct signals yield
  `high`; one direct signal yields `medium`; a path/name heuristic alone
  yields `low`; contradictory direct signals yield `conflicting`. Conflicting
  evidence is never silently resolved by precedence.
- Preserve the exact vendor version string. For normalized major version,
  parse legacy `1.x` forms as major `x` and modern forms as their first
  numeric component; preserve update/build suffixes as separate fields.
  Unparseable values remain unknown rather than being coerced.
- Java libraries, JDBC drivers, or Maven coordinates published by Oracle do
  not by themselves classify the installed runtime as Oracle JDK. Runtime
  distribution requires runtime-specific executable/release/package evidence.
- A direct signal is an explicit Java release property, operating-system
  package record, binary version metadata read without executing the binary,
  or a verified service/process executable path. A path or filename match is
  heuristic. Two signals are independent only when they come from different
  source types; two files copied from the same package database are one
  source.
- Link a process to an application only with direct executable-path,
  parent-process, service configuration, or artifact-hash evidence. A shared
  host or matching display name alone is not a link.
- Link repository build coordinates to discovered artifacts only on exact
  normalized coordinate or content-hash matches. Each link records rule ID,
  source observations, and knowledge-base version for explanation.
- Knowledge-base rules are deterministic and versioned; license rules are
  separate from runtime identification. No license entitlement conclusion is
  produced.

The PRD must define classification for standalone services, application
servers, desktop applications, embedded runtimes, build environments,
scheduled jobs, containerized workloads, development environments, build
artifacts, dormant installations, historical applications, and unknown
workloads. Discovery methods include local execution, authorized SSH/WinRM,
customer-managed tools, scheduled collector runs, read-only APIs, offline
imports, and read-only Kubernetes access; only local execution and offline
imports are MVP requirements.

The versioned distribution knowledge base must include Oracle JDK, Oracle
OpenJDK, historical Sun Java, Eclipse Temurin, AdoptOpenJDK, Microsoft Build
of OpenJDK, Amazon Corretto, Azul Zulu and Prime, BellSoft Liberica, Red Hat
OpenJDK, IBM Java, IBM Semeru, GraalVM, SAP SapMachine, and unknown/custom
builds. Alibaba Dragonwell and Tencent Kona are optional. It must represent
Java 5, 6, 7 and modern releases. Installation signatures, runtime release
metadata, aliases, executable/package names, OS support, lifecycle references,
and compatibility notes are versioned identification data; licensing
interpretation is maintained separately.

Coverage reports must include expected and scanned counts, rates, and typed
gaps such as authentication/permission failure, network or source unavailable,
unsupported platform, filesystem denial, timeout, inaccessible repository,
retention limit, unavailable registry, unknown vendor, unknown ownership, and
conflicting observations. The denominator is the customer-configured expected
asset/source list. An asset counts as successfully scanned only when all
required scopes for it are `complete`; partial outcomes and their counts are
reported separately. A rate is scoped to configured discovery objects, not a
claim about all Java installations in an enterprise.

Proposed internal interfaces:

```text
Collector.Scan(ctx context.Context, configJSON []byte) (EvidenceBundleV1, error)
BundleStore.Import(ctx context.Context, rawBundle []byte) (ImportReportV1, error)
Classifier.Classify(observation ObservationV1, kb KnowledgeBaseV1) ClassificationV1
Correlator.Correlate(observations []ObservationV1, kb KnowledgeBaseV1) []CorrelationLinkV1
Coverage.Calculate(expected []ExpectedAssetV1, outcomes []ScanOutcomeV1) CoverageReportV1
Reporter.Export(ctx context.Context, snapshot InventorySnapshotV1, format ExportFormatV1) (ExportResultV1, error)
```

`ClassificationV1` contains `observation_id`, nullable `vendor_id`,
nullable `distribution_id`, nullable `version`, `confidence`,
`rule_ids[]`, `evidence_ref_ids[]`, and `conflict_fields[]`.
`CorrelationLinkV1` contains `link_id`, `left_observation_id`,
`right_observation_id`, `relation`, `confidence`, `rule_id`, and
`knowledge_base_version`.
`ExpectedAssetV1` contains `asset_id` and `required_scopes[]`.
`InventorySnapshotV1` contains `generated_at_utc`, `knowledge_base_version`,
assets, observations, correlation links, and coverage.
`ExportFormatV1` is `json | html | csv`. `ExportResultV1` contains `format`,
`row_count`, output `sha256`, and typed `issues[]`; output paths are returned
only to the local CLI and are not embedded in the inventory.

`ImportReportV1` contains `status: imported | already_imported | rejected`,
`run_id`, non-negative `assets_inserted`, `observations_inserted`,
`evidence_refs_inserted`, `outcomes_inserted`, and `issues[]`. Each issue
contains `code`, `json_pointer`, and a sanitized message. `CoverageReportV1`
contains `expected_count`, `complete_count`, `partial_count`, `failed_count`,
`unscanned_count`, and nullable `coverage_rate`; with zero expected objects,
the rate is null. Otherwise `coverage_rate` is a decimal percentage from 0
through 100 rounded to one decimal place. `CorrelationLinkV1.relation` is
`runs_on | builds | packages | deploys | contains_runtime | observed_in`;
`confidence` uses the same four-value enum as observations. Exit code 0 means
complete, 2 partial, 3 failed, 4 invalid input/configuration, 5
storage/migration failure, and 130 cancellation.
Errors preserve target, operation, and reason. No failure may become a
successful empty inventory.

### MVP boundary

The first usable release is a local, offline-capable CLI. It includes:

- Go collector scaffold and versioned, read-only scan contract.
- Windows and Linux local discovery for Java executables, release metadata,
  embedded JVM library paths, relevant package metadata, processes, and
  service evidence where permissions allow.
- Python/Pydantic orchestration with SQLite inventory, JSON evidence import,
  and deterministic JSON/HTML/CSV reports.
- A versioned distribution knowledge base covering required historical and
  current vendor families, with unknown/conflicting values retained rather
  than guessed.
- Filesystem/artifact scan integration selected only after a Syft evaluation
  gate; native detection must remain usable if the optional tool is absent.
- Explicitly scoped local Git repository and historical application-log
  scanning are part of the first usable MVP, after the host inventory contract
  is stable. Repository scanning reads `pom.xml`, `build.gradle`,
  `build.gradle.kts`, `settings.gradle`, `settings.gradle.kts`,
  `gradle.lockfile`, `.mvn/wrapper/maven-wrapper.properties`, Dockerfiles,
  and Kubernetes YAML manifests. MVP repository scanning is build/deployment
  metadata only; Java source AST analysis is a later optional source-analysis
  integration. It does not invoke Git, Maven, Gradle, build scripts, hooks, or
  network calls. Log scanning accepts UTF-8 `.log`, `.txt`, and JSONL files
  from configured local paths only. It stores extracted signature IDs,
  timestamps, and evidence hashes/references, never source or raw log lines.
  Network repository APIs and centralized log integrations are later optional
  sources.
- Evidence correlation and coverage/confidence reporting for explicitly
  configured assets and sources.
- Windows and Linux are the first local host targets; macOS local collection
  is a subsequent platform gate.
- CSV is the first spreadsheet-compatible export. XLSX is deferred until a
  separate library/license/security review; JSON and HTML remain supported.

#### Decisions recorded during review

- The user approved a hybrid Go collector and Python/Pydantic orchestration
  layer, with the full product vision documented and an offline local MVP
  delivered first.
- The user approved local-path-only repository and historical-log scanning
  for the first usable MVP, using the file formats listed above. Remote
  repository and SIEM connectors remain later optional phases to avoid
  network dependence and reduce data exposure.
- The user chose CSV before XLSX. XLSX is deferred until its dependency,
  license, and security review is complete; this keeps the first release's
  reporting path dependency-light.
- The user approved the configurable resource defaults and path-containment
  behavior below. Limits produce explicit incomplete outcomes instead of
  hiding scan gaps.
- The user approved versioned bundle compatibility, verified pre-migration
  backups, forward-only transactional migrations, and restore-based rollback
  to prevent silent inventory loss.

#### Resource and input limits

Defaults are configurable per scan, with a hard stop and typed
`resource_limit` outcome rather than silent truncation:

- imported bundle: 64 MiB and 50,000 observations;
- local repository: 100,000 files and 1 GiB of total file content;
- each log: 16 MiB, aggregate logs: 256 MiB per run, and each line: 64 KiB;
- maximum path depth: 64; do not follow symbolic links outside a configured
  root;
- one local scan run: 15 minutes by default, with a configurable ceiling of
  2 hours.

Files over limits are not partially parsed. A report records the source,
configured limit, counts read, and incomplete status. Archive expansion is
not performed by the native collector; optional artifact scanners must apply
their own documented limits before adoption.

The MVP does not promise remote SSH/WinRM execution, API connectors, a hosted
hub, Kubernetes or registry scanning, an interactive dashboard, continuous
monitoring, or MSP multi-tenancy. These are later roadmap phases.

### Phased delivery

The initial implementation targets Go 1.24 and Python 3.12. Phase 0 creates
the toolchain scaffolding and shared contract-test harness; from
`Java Discovery IQ/python`, run `python -m pytest ../tests/contract` to
exercise both validators against the same fixtures. Phase 6 adds a dedicated
Windows/Linux CI matrix for the Go and Python checks.

| Phase | Owner role | Outcome and exit gate | Stop/rollback condition |
|---|---|---|---|
| 0. Component and contract validation | Product Architect + Security Reviewer | Decision register in `Java Discovery IQ/IMPLEMENTATION_PLAN.md` records Go/Python boundary, evidence schema, threat model, and candidate results; contract fixtures have identical Go/Python accept/reject outcomes | Reject candidates failing license/security/accuracy gates; do not add dependencies or start adapters |
| 1. Local inventory foundation | Collector Engineer + Python Platform Engineer | CLI, typed models, SQLite migrations, import/export, and outcomes; complete/partial/failed/rejected fixtures have the specified records and exit codes | If contract tests disagree, stop both implementations before any inventory migration is released |
| 2. Host and runtime discovery | Collector Engineer | Windows/Linux filesystem, process, service, package, and embedded JVM evidence; fixture suite verifies each required vendor family, permissions, aliases, and deduplication | Disable the affected source/OS adapter on unsafe access, execution, or false attribution; keep other scan scopes available |
| 3. Distribution intelligence | Knowledge-base Maintainer + Product Owner | Versioned vendor/signature database covers required vendors and Java 5/6/7 plus modern versions; ambiguous/conflicting fixtures remain unknown/conflicting | Revert the knowledge-base version and preserve normalized observations when fixture accuracy fails |
| 4. Artifact, repository, and log sources | Discovery Engineer + Security Reviewer | Optional Syft evaluation, local repository metadata, and bounded UTF-8 logs; each source passes redaction, limit, path, and failure tests | Feature-disable the source on data leakage, resource-limit bypass, or wrong-root access; retain existing inventory |
| 5. Correlation and coverage | Intelligence Engineer | Application/runtime/repository links and coverage reports; golden cases distinguish complete, partial, failed, and unscanned assets | Disable a correlation rule on false links; retain observations and prior coverage snapshots |
| 6. Usable local release | Release Engineer + Product Owner | Offline CLI summaries and HTML/JSON/CSV export; packaged end-to-end fixtures scan/import/report without external connectivity | Withhold release on privacy, integrity, or offline failures; restore prior CLI and verified database backup |
| 7. Enterprise extensions | Platform/Security/Operations Owners | Remote orchestration, connectors, central inventory, Kubernetes, continuous discovery, and MSP isolation pass separate identity, tenancy, retention, audit, and operational gates | Do not enable service/connector/tenant features when any gate fails; disable the feature and restore prior deployment/data backup |

The PRD and implementation plan must preserve this ordering while allowing
phase gates to defer optional sources without blocking native local discovery.
The first usable MVP includes local repository/log sources and CSV reporting;
the phase ordering places them after the evidence and host discovery contracts
they depend on. XLSX export and macOS are deferred. The initial local CLI and
inventory remain usable without a candidate third-party scanner.

### Security, privacy, and operational constraints

- Default collection is read-only and uses least-privilege OS-specific
  permissions; unsupported or denied reads become explicit gaps.
- Do not collect credentials, environment secrets, source contents, or raw log
  payloads by default. Define field allowlists and redaction tests for every
  source.
- Treat imported bundles, source metadata, and logs as untrusted data. No
  embedded instructions may trigger commands or alter scanner behavior.
- Never execute discovered Java binaries, repository build files, scripts,
  log content, or imported bundle content. Validate UTF-8 and schema before
  processing; reject paths escaping configured roots and enforce the resource
  limits above.
- Sanitize error summaries to 1,024 characters and exclude command lines,
  environment values, raw log lines, and credentials. Escape all untrusted
  values in HTML output; use RFC 4180 CSV quoting and prefix spreadsheet
  formula-significant cell values (`=`, `+`, `-`, `@`) with an apostrophe.
- Offline operation must not require telemetry or external connectivity.
- Bundle integrity uses content hashes; signing and release authenticity are
  release requirements before enterprise deployment.
- Before central or MSP work, require authenticated principals, least-
  privilege roles, scoped read-only connector credentials stored in an OS
  credential store (never logged or serialized), TLS/mTLS transport, immutable
  audit events, tenant-scoped data keys/queries, retention/deletion policy,
  and tests that prove cross-tenant access is denied. Tenant ID must be
  derived from the authenticated principal, never trusted from imported data.
- Migrations must create a verified SQLite backup and apply transactionally.
  Schema migrations are forward-only and preserve all observations; downgrade
  means restoring the backup and prior CLI, not running a lossy reverse
  migration. Support current and immediately previous evidence-bundle schema
  versions. Use SQLite's online backup API, verify the backup with
  `PRAGMA integrity_check`, record its SHA-256 and pre-migration row counts,
  then migrate in a transaction. Roll back if migration or post-migration
  schema/row-count checks fail. Restore the verified backup, run
  `PRAGMA integrity_check` again, compare the recorded counts, and generate a
  smoke report. A failed restore check aborts release and requires operator
  recovery; the application must not delete or overwrite the backup.
  Releases are staged local-only first; optional integrations are
  feature-disabled by default.

### Candidate reuse decision gates

JFind, Syft, Azure Discover Java Apps, osquery, AppCAT/Konveyor, and other
candidate tools are evaluation targets, not required product dependencies.
Before adoption, document:

1. supported OSes, runtimes, archive formats, and discovery semantics;
2. maintenance and release health;
3. license and transitive component obligations for the intended distribution;
4. security posture, permissions, network behavior, and data handling;
5. deterministic behavior, performance, failure reporting, and testability;
6. whether subprocess/CLI integration can be isolated behind an adapter.

Use an optional adapter where feasible; keep core local inventory functional
without a candidate dependency. Findings about current capabilities and
licenses must be sourced from project-controlled documentation and verified
before they are stated in the PRD as facts.

Current primary-source checks support only these bounded claims:

| Candidate | Verified capability and caveat | License/release gate |
|---|---|---|
| [JFind](https://github.com/petrarca/jfind) | Runtime file discovery on Windows, Linux, and macOS; its evaluator executes discovered Java binaries and it inventories runtimes rather than application deployments. Do not run the original evaluation path on customer hosts; reuse only if execution is removed/disabled and tests prove that invariant. | MIT; the license does not remove the execution-safety and accuracy gates. Sources: [scanner README](https://github.com/petrarca/jfind/blob/main/scanner/README.md), [evaluation code](https://github.com/petrarca/jfind/blob/main/scanner/java_finder.go#L55-L69), [license](https://github.com/petrarca/jfind/blob/main/LICENSE). |
| [Syft](https://github.com/anchore/syft) | SBOM and package/artifact inventory for filesystems, images, and archives, including Java archive cataloging; not documented live JVM process discovery. | Apache-2.0. Sources: [README](https://github.com/anchore/syft/blob/main/README.md), [Java cataloger](https://github.com/anchore/syft/blob/main/syft/pkg/cataloger/java/cataloger.go#L20-L42), [license](https://github.com/anchore/syft/blob/main/LICENSE). |
| [Azure Discover Java Apps](https://github.com/Azure/discover-java-apps) | Agentless SSH client for Linux VMs, with documented discovery centered on Spring applications; client binaries are listed for Linux, Windows, and macOS. | MIT; latest visible release was v0.0.9 in May 2023 and ongoing maintenance was not verified. Sources: [README and limitations](https://github.com/Azure/discover-java-apps/blob/main/README.md), [license](https://github.com/Azure/discover-java-apps/blob/main/LICENSE), [releases](https://github.com/Azure/discover-java-apps/releases). |
| [osquery](https://github.com/osquery/osquery) | Generic process, command-line, and port inventory that could supply runtime observations; it is not a Java application classifier. | Apache-2.0 OR GPL-2.0-only at the user's choice; do not bundle until distribution terms are reviewed. Sources: [license](https://github.com/osquery/osquery/blob/master/LICENSE), [process schema](https://github.com/osquery/osquery/blob/master/specs/processes.table), [README](https://github.com/osquery/osquery/blob/master/README.md). |
| [AppCAT for Java](https://learn.microsoft.com/en-us/azure/migrate/appcat/java?view=migrate) | Preview application source/binary static analysis and migration assessment, not an enterprise endpoint inventory. Telemetry is collected by default according to the current documentation. | Exact license of the complete v7 distribution was not verified; exclude as a required or bundled MVP dependency until license and telemetry behavior are acceptable. Sources: [Microsoft documentation](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/migrate/appcat/java-preview.md). |
| [Konveyor Kantra](https://github.com/konveyor/kantra) | Optional application analysis extension, separate from runtime inventory. | Apache-2.0 upstream; verify exact version and transitive terms before packaging. Sources: [README](https://github.com/konveyor/kantra/blob/main/README.md), [license](https://github.com/konveyor/kantra/blob/main/LICENSE). |

Repository activity dates are volatile and are not a support commitment; the
PRD should include an "evaluated on" date for volatile project status. These
checks do not verify production readiness, accuracy on customer estates, or
commercial suitability. AppCAT and osquery must remain optional and
customer-controlled unless their telemetry, licensing, and deployment gates
are separately passed.

## Alternatives considered

- **Python-only collector:** simpler initial development and shared data models,
  but conflicts with the goal of a portable endpoint binary and can impose a
  Python runtime on scanned machines. The hybrid boundary is preferred, subject
  to a Phase 0 serialization/packaging spike.
- **Adopt JFind as the product:** its MIT license and runtime scan could reduce
  initial work, but its evaluator executes discovered Java binaries and its
  scope is runtime inventory rather than application correlation. Do not
  adopt its execution path without a security gate; evaluate isolated
  techniques selectively instead.
- **Build a broad central platform first:** would enable centralized workflows
  sooner, but adds hosting, identity, data isolation, and operational burden
  before the offline scanner proves product value. Defer until local inventory
  and evidence quality meet gates.
- **Use external scanners as mandatory runtime dependencies:** reduces
  duplicate scanning logic but violates graceful offline operation and makes
  product availability dependent on third-party installation. Integrate
  optionally behind adapters.

## Change list

| Path | Change |
|---|---|
| `docs/designs/java-discover-iq.md` | Modify: maintain the technical/product design and acceptance baseline |
| `docs/designs/java-discover-iq.review.md` | Modify: maintain consolidated independent findings, reviewer status, and resolution record |
| `Java Discovery IQ/PRD.md` | Create: product vision, user/persona needs, scope, requirements, evidence model, security/privacy requirements, integrations, roadmap, and measurable outcomes |
| `Java Discovery IQ/IMPLEMENTATION_PLAN.md` | Create: MVP-first phases, dependencies, decision register, gates, deliverables, verification evidence, risks, rollout, and rollback |

## Acceptance criteria

1. **AC-1 — Product vision:** The PRD states the product problem, target
   personas, product outcomes, and non-goals. Manual proof: scope checklist in
   `Java Discovery IQ/IMPLEMENTATION_PLAN.md` §Verification and traceability.
2. **AC-2 — Requirements traceability:** Every PRD requirement has a unique
   ID and maps to a phase deliverable and proof. Manual proof: requirement-
   to-gate matrix in the implementation plan has no unmapped requirement.
3. **AC-3 — MVP boundary:** The PRD makes the offline local MVP boundary
   explicit, including Windows/Linux, local repository/log inputs, JSON/HTML/
   CSV outputs, and deferred macOS/XLSX/remote connectors. Manual proof:
   `PRD.md` §MVP scope matches implementation-plan phases 1–6.
4. **AC-4 — Evidence contract:** The documents specify the version-1 JSON
   fields, enums, hashes, SQLite entities, idempotency, and status/exit-code
   semantics. Manual proof: contract checklist compares `PRD.md` against the
   schema in this design and verifies every field has a type and rule.
5. **AC-5 — Cross-language boundary:** Go owns local collection and bundle
   generation; Python owns Pydantic validation, SQLite, correlation, and
   reporting. Manual proof: Phase 0/1 plan requires the same valid and invalid
   bundle fixtures to be accepted/rejected identically by Go and Python.
6. **AC-6 — Runtime confidence:** The PRD defines direct versus heuristic
    evidence and the high/medium/low/conflicting classification rules. Manual
    proof: each confidence label has a matching golden case in the plan.
7. **AC-7 — Coverage semantics:** The PRD defines expected-asset denominator,
    complete/partial/failed/unscanned counts, and zero-denominator behavior.
    Manual proof: each coverage state has an example in the plan's golden-case
    matrix.
8. **AC-8 — Licensing separation:** Runtime identification is independent of
   licensing rules, and Oracle results are potential exposure rather than
   entitlement conclusions. Manual proof: terminology check finds no
   entitlement assertion in the PRD or plan.
9. **AC-9 — Candidate-source accuracy:** Every external capability/license
   claim includes an evaluated date and primary source, and uncertainty is
   labeled. Manual proof: source audit opens each cited project-controlled
   source and records the claim-to-source mapping.
10. **AC-10 — Read-only behavior:** The PRD prohibits executing discovered
     binaries, builds, scripts, logs, and bundles. Manual proof: security test
     plan includes a canary executable and confirms no scanner path launches
     it.
11. **AC-11 — Data minimization:** Credentials, raw command lines, source
     content, and raw logs are excluded from default collection and retention.
     Manual proof: collection-field allowlist and redaction test cases cover
     each source.
12. **AC-12 — Input bounds:** The PRD specifies root containment and
     configurable byte/count/time limits. Manual proof: boundary test matrix
     includes over-limit, traversal, and malformed-input cases.
13. **AC-13 — Report encoding:** The PRD specifies HTML escaping and CSV
     formula-injection protection. Manual proof: HTML/CSV test vectors contain
     `=`, `+`, `-`, `@`, markup, quotes, and embedded newlines and produce
     inert output.
14. **AC-14 — Offline behavior:** The MVP requires no network, telemetry,
     cloud service, AI, or permanent endpoint agent. Manual proof: offline
     acceptance procedure runs scan/import/report with network access disabled.
15. **AC-15 — Optional dependencies:** No candidate scanner or commercial
    service is mandatory for the MVP, and each candidate has an adoption gate.
    Manual proof: dependency inventory marks every candidate optional and
    phase-gated.
16. **AC-16 — Schema migration:** The implementation plan specifies current/
     previous evidence-bundle support and verified backups before forward-only
     transactional migrations. Manual proof: migration checklist verifies
     backup hash, schema version, and retained record counts.
17. **AC-17 — Rollback:** The implementation plan specifies rollback triggers
     and restore verification. Manual proof: rollback rehearsal restores the
     prior CLI/database backup, runs `PRAGMA integrity_check`, compares record
     counts, and generates a smoke report.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Platform-specific discovery gaps or permission variance | Record supported scope and per-target outcomes; make incomplete coverage visible |
| Vendor/version heuristics overstate certainty | Preserve evidence, confidence, unknown and conflict states; require fixtures for signatures |
| A reused scanner executes a discovered binary or collects unexpected data | Review execution paths and network/telemetry behavior before adoption; isolate candidates and provide native fallback |
| License changes or incompatible transitive terms | Verify exact versions/licenses at adoption gates and repeat before releases |
| Third-party scanner changes break results | Pin evaluated versions, wrap with adapters, normalize outputs, and retain native fallback |
| Log/repository scanning exposes sensitive content | Minimize and redact locally, store references/hashes by default, and provide explicit scope configuration |
| Large or adversarial inputs exhaust local resources | Enforce configurable byte/count/time limits, stop with a typed incomplete outcome, and test boundary/exhaustion cases |
| Correlation creates false application ownership | Keep links evidence-backed, confidence-scored, explainable, and reviewable |
| Centralization creates security or tenancy exposure | Defer central/MSP phases until authenticated-principal derivation, least-privilege authorization, scoped credential storage, TLS, audit, tenant isolation, retention/deletion, and cross-tenant denial tests pass review |
| Go/Python schema drift | Define versioned cross-language contract and compatibility tests in Phase 0/1 |
| A schema change corrupts or strands local inventory | Back up and verify before forward-only transactional migration; restore backup with previous CLI to roll back; do not implement lossy downgrade |
| Product scope becomes too broad before MVP evidence quality is proven | Enforce phase gates; later sources remain optional and independently deferrable |
| Commercial overlap or intellectual-property/conflict obligations | Obtain independent IP, product-overlap, and outside-business review before commercialization; do not use confidential employer/customer material |
| Restricted runtime binaries used as fixtures | Use freely redistributable distributions and synthetic metadata/signature fixtures; do not bundle proprietary Oracle binaries without appropriate rights |

## Open questions

- **Owner: Product Owner; gate: before licensing-intelligence implementation.**
  Appoint a legal/licensing reviewer before licensing rules are authored or
  released. This is a non-blocking organizational gate for the inventory MVP;
  until then, reports state potential exposure and evidence only and make no
  entitlement conclusions.
