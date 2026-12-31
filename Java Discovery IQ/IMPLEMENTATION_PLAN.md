# Java Discover IQ — Implementation Plan

**Status:** Baseline plan derived from the approved design

**Requirements:** [Product Requirements Document](PRD.md)

**Technical design:** [Approved design](../docs/designs/java-discover-iq.md)

**Review record:** [Independent design review](../docs/designs/java-discover-iq.review.md)

**Planning note:** Phases are ordered delivery gates, not calendar estimates.

## 1. Delivery objective

Build a usable, offline-first local Java inventory before investing in
central hosting or commercial connectors. The MVP is a Windows/Linux local
CLI with a transient Go collector, Python/Pydantic orchestration, SQLite
inventory, evidence correlation, coverage reporting, and JSON/HTML/CSV
exports. It includes explicit local repository and historical-log scanning
after the evidence and host-discovery contracts are stable.

Do not begin implementation until Phase 0's contract, threat-model, and
candidate-reuse decisions are recorded. No phase may weaken the requirements
that collection is read-only, findings retain evidence provenance, and
incomplete scans never appear as successful empty inventories.

## 2. Proposed project layout

All product implementation is planned under this new folder. These are
proposed future paths; this task creates only the PRD and plan.

```text
Java Discovery IQ/
├── go/
│   └── collector/
│       ├── cmd/discover-iq-collector/
│       ├── internal/config/
│       ├── internal/filesystem/
│       ├── internal/processes/
│       ├── internal/services/
│       ├── internal/packages/
│       └── internal/evidence/
├── python/
│   ├── pyproject.toml
│   └── src/java_discover_iq/
│       ├── cli/
│       ├── config/
│       ├── models/
│       ├── discovery/
│       ├── knowledge/
│       ├── evidence/
│       ├── inventory/
│       ├── correlation/
│       ├── coverage/
│       ├── reporting/
│       └── adapters/
├── contracts/
│   └── v1/
│       ├── evidence-bundle.schema.json
│       ├── scan-config.schema.json
│       └── knowledge-base.schema.json
├── knowledge-base/
│   ├── distributions/
│   ├── signatures/
│   └── licensing/
├── tests/
│   ├── go/
│   ├── python/
│   ├── contract/
│   ├── integration/
│   └── fixtures/
├── deployment/
├── docs/
├── PRD.md
└── IMPLEMENTATION_PLAN.md
```

The Go collector owns read-only host collection and `EvidenceBundleV1`
generation. Python owns CLI orchestration, Pydantic validation, SQLite,
knowledge-base loading, deterministic correlation/coverage, and reports.
The JSON contract is the only cross-language persistence/API boundary; do
not share or duplicate business rules in both languages.

## 3. Decision register

| Decision | Baseline | Gate / rationale |
|---|---|---|
| Product scope | Full long-term Discover IQ vision; local offline MVP first | User approved this scope |
| Collector/orchestrator | Go collector + Python/Pydantic intelligence | User approved; validate bundle/config contract in Phase 0 |
| Asset identity | Persisted or customer-supplied UUIDv4; no OS fingerprinting or automatic host merge | User privacy and deterministic correlation; customer-managed UUIDs must be unique |
| First local targets | Windows and Linux | macOS follows its own platform/fixture gate |
| Repository/log input | Explicit local roots; Maven/Gradle/deployment metadata and UTF-8 `.log`, `.txt`, JSONL | User approved local-only MVP; no network or build command execution |
| Reporting | JSON, HTML, CSV; XLSX deferred | User chose CSV first; defer exporter dependency/license/security decision |
| Resource defaults | 64 MiB/50k observations per bundle; 100k files/1 GiB per repository; 16 MiB per log/256 MiB aggregate/64 KiB per line; 64 levels; 15 minutes, configurable to a 2-hour ceiling | User approved defaults and path containment; exceedance yields typed incomplete outcome |
| Database | Local SQLite; transactionally imported bundles; forward-only schema migrations | User approved verified backup and restore-based rollback |
| JFind | Do not execute original evaluator against customer hosts; reuse only if binary execution is removed/disabled and verified | Evaluation risk and no-execution invariant |
| Syft | Optional artifact/SBOM adapter, never required for native discovery | Evaluate exact version, accuracy, resource bounds, and license before adoption |
| osquery | Optional customer-managed source; do not bundle before dual-license distribution review | Avoid introducing licensing/deployment obligations |
| Azure Discover Java Apps | Optional Linux/Spring technique or source; not the cross-platform core | Bounded overlap; maintenance status is not assumed |
| AppCAT/Konveyor | Optional downstream application assessment; no required/bundled AppCAT dependency until license and telemetry review | AppCAT complete v7 license was not verified |
| Oracle assessment | Potential exposure only; licensing rules in a separate versioned dataset and release gate | Legal/licensing reviewer must be appointed before implementation of those rules |
| External connectivity / AI | None required; offline flow is release acceptance | Core product works without cloud, commercial API, telemetry, or AI |

## 4. Phases and work packets

### Phase 0 — Contract, threat model, and reuse evaluation

**Owner roles:** Product Architect, Collector Engineer, Python Platform
Engineer, Security Reviewer.

**Work**

- Create and review JSON Schema for `EvidenceBundleV1`, `ScanConfigV1`,
  `KnowledgeBaseV1`, `ScanOutcomeV1`, and typed results/errors.
- Create shared valid/invalid JSON fixtures for UUIDs, UTC timestamps,
  duplicate keys, unknown fields/enums, bad hashes, invalid paths, bounds,
  outcome consistency, and unsupported schema versions.
- Implement Go/Python parse-only contract spikes; verify exact config bytes
  and bundle-byte hashing without duplicated serializers.
- Scaffold the Go 1.24 and Python 3.12 toolchains and a shared pytest contract
  harness that exercises both validators against the same fixtures.
- Threat-model file system scanning, imported bundles, local repositories,
  logs, reports, SQLite storage, and future connector trust boundaries.
- Evaluate JFind, Syft, Azure Discover Java Apps, osquery, AppCAT/Konveyor
  against the adoption criteria in the PRD; record licenses, exact versions,
  permissions, execution/network/telemetry behavior, accuracy, and
  maintenance evidence.
- Record decisions in this plan's decision register; do not create or bundle
  a candidate dependency unless its gate passes.

**Exit gate**

- Go and Python accept/reject every contract fixture identically.
- The Go collector has no code path that executes discovered Java binaries.
- The threat model identifies all inputs, outputs, trust boundaries, and
  mitigations.
- Each reusable component is accepted with evidence or explicitly rejected/
  deferred.

**Stop condition:** Any contract mismatch, execution behavior, unacceptable
license, hidden network/telemetry behavior, or unresolved trust boundary stops
the dependent adapter/phase. Continue native local inventory only where safe.

### Phase 1 — Local inventory foundation

**Owner roles:** Python Platform Engineer, Collector Engineer.

**Work**

- Create Go module, Python package, CLI shell, Pydantic strict models, shared
  contract fixtures, and SQLite schema version 1.
- Implement database tables, constraints, indexes, foreign keys, local
  `app_state` UUIDv4, and atomic bundle import.
- Implement typed import results, `already_imported`, conflicting run-ID
  rejection, CLI result envelope, and exit codes 0/2/3/4/5/130.
- Implement report/export interfaces for JSON/HTML/CSV, with safe output
  directories and deterministic serialization.
- Add SQLite backup/migration support and startup integrity checks.

**Acceptance and tests**

- `go test ./...` in `go/collector` validates collector contract models.
- `python -m pytest` in `python/` validates strict models, CLI results,
  SQLite constraints, idempotency, and migration behavior.
- Contract tests in `tests/contract/` run shared valid/invalid fixtures
  through Go and Python.
- A bundle with one failed scope imports as partial; invalid bundle imports
  write no inventory rows; repeated run/hash is idempotent; same run ID with
  a different bundle hash is rejected.
- Complete, partial, failed, rejected, and storage-failure CLI results use
  the exact documented status and exit code.

**Stop/rollback:** If Go/Python contract tests disagree, stop both
implementations before publishing a database schema. Restore a verified
pre-migration backup if schema or import tests fail.

### Phase 2 — Windows/Linux host and runtime discovery

**Owner role:** Collector Engineer.

**Work**

- Implement explicit-root filesystem traversal, Java launcher and JVM library
  metadata discovery, release-file parsing, package metadata, process
  inventory without command lines, and service configuration reads.
- Use OS file identity to deduplicate aliases/symlinks where available;
  otherwise deduplicate by normalized path plus version.
- Emit one typed outcome per configured scope; map access denial,
  unsupported features, timeouts, and resource limits to gaps.
- Implement embedded-runtime parent-path association without asserting
  ownership absent direct evidence.
- Use synthetic fixtures and freely redistributable Java distributions only.

**Acceptance and tests**

- Golden fixtures cover multiple JDKs on one host, symbolic-link
  deduplication, embedded JRE parent association, missing `release` file,
  conflicting vendor metadata, package metadata, and inaccessible paths.
- An Oracle JDBC artifact on Temurin is not classified as Oracle JDK.
- A stopped-container artifact is not reported as active host execution;
  container discovery itself remains deferred until its phase.
- A short-lived process is represented only when direct process/service/log
  evidence is available; the scanner does not claim historical activity from
  a snapshot that did not observe it.
- Process discovery never stores raw command lines or environment values.

**Stop/rollback:** Disable the affected scanner source/OS adapter if it
escapes roots, executes a discovered file, leaks disallowed fields, or
misclassifies conflicting direct evidence. Other completed scopes remain
available and visible.

### Phase 3 — Distribution knowledge base

**Owner roles:** Knowledge-base Maintainer, Product Owner.

**Work**

- Create versioned distribution and signature data for every required vendor
  and unknown/custom builds; add optional Dragonwell/Kona entries only when
  sourced and verified.
- Cover Java 5, 6, 7, and modern releases; preserve original version text,
  normalized major version, update/build suffixes, aliases, supported OS,
  executable/package names, release metadata, lifecycle references, and
  compatibility notes.
- Implement the RE2-compatible rule validator and stable rule IDs.
- Keep licensing rule data separate; do not write commercial entitlement
  logic before legal/licensing review is assigned.

**Acceptance and tests**

- `python -m pytest` includes schema validation and golden classification
  cases for each required vendor family and Java version band.
- High/medium/low/conflicting confidence matches the direct/heuristic
  evidence rules exactly.
- Oracle JDBC/library evidence alone never yields Oracle JDK.
- Unknown/missing/conflicting properties stay unknown/conflicting and retain
  all source references; no guessed vendor/version fallback exists.
- Every fact-bearing signature cites a primary source and an evaluation date.

**Stop/rollback:** Revert the knowledge-base version if a required golden case
fails; preserve the observations and report unknown/conflicting results until
the rule is corrected and revalidated.

### Phase 4 — Artifacts, local repositories, and historical logs

**Owner roles:** Discovery Engineer, Security Reviewer.

**Work**

- Evaluate Syft for optional filesystem/archive/artifact SBOM input. Do not
  make Syft a runtime requirement; keep native host discovery usable without
  it.
- Parse only configured local Maven/Gradle and deployment metadata:
  `pom.xml`, Gradle build/settings files and lockfiles, Maven wrapper
  properties, Dockerfiles, and Kubernetes YAML.
- Do not invoke Git, Maven, Gradle, build scripts, wrappers, hooks, or
  network calls. Defer Java source AST parsing to a separately reviewed
  optional source-analysis phase.
- Scan only explicitly configured UTF-8 `.log`, `.txt`, and JSONL files.
  Extract known signature IDs/timestamps and hashes; never retain raw lines.
- Enforce the approved path, size, depth, line, file-count, and runtime
  limits. Do not expand archives in the native collector.

**Acceptance and tests**

- Fixtures cover local repositories with missing build files, Gradle/Maven
  dependency declarations, deployment manifests, nested archives presented
  to an optional artifact adapter, historical Java log signatures, malformed
  UTF-8/JSONL, and retention gaps.
- Malicious source/log fixtures containing prompt-like instructions or
  shell syntax are treated as data; no process is launched and no instruction
  changes scanner behavior.
- Out-of-root paths, symlink escapes, overlong lines, over-limit files,
  oversized bundles, and aggregate limits yield typed rejection/incomplete
  results without unbounded reads.
- Golden logs do not appear in SQLite or reports; only signature IDs,
  timestamps, and evidence hashes/references remain.

**Stop/rollback:** Feature-disable an adapter on data leakage, unexpected
network behavior, resource-limit bypass, wrong-root reads, or loss of
offline behavior. Keep previous inventory records intact.

### Phase 5 — Correlation and coverage

**Owner roles:** Intelligence Engineer, Product Owner.

**Work**

- Implement deterministic distribution classification, installation/process
  deduplication, and evidence-backed links among applications, repositories,
  artifacts, and runtime observations.
- Implement expected asset/source configuration, typed gaps, confidence,
  coverage counts/rate, and explanatory links.
- Persist rule IDs, source observations, and knowledge-base version with each
  correlation.
- Keep potential Oracle exposure rules separate from vendor classification.

**Acceptance and tests**

- Golden cases cover installed-but-not-running, running process, embedded
  runtime, source-only/build artifact, stopped image, discarded build-stage
  evidence, historical log-only application, short-lived scheduled job,
  unknown owner, and conflicting observations.
- A coverage fixture with configured expected assets reports expected,
  complete, partial, failed, and unscanned counts; rate equals complete /
  expected and is null when expected is zero.
- The report never describes coverage as the proportion of all Java
  installations found.
- Correlation requires direct executable path, parent process, service
  configuration, artifact hash, or exact normalized build coordinates; same
  host/name alone creates no link.
- A false correlation rule can be disabled without deleting underlying
  observations.

**Stop/rollback:** Disable any rule that fails golden cases or creates
unsupported ownership/vendor claims; retain the underlying evidence and
previous coverage snapshot.

### Phase 6 — Usable offline local release

**Owner roles:** Release Engineer, Product Owner, Security Reviewer.

**Work**

- Complete scan → bundle → import → inventory → correlation → coverage →
  report flows on Windows and Linux with network disabled.
- Produce safe JSON, HTML, and CSV exports. Defer XLSX until an approved
  writer/license/security review.
- Package the collector as an ephemeral executable, not a permanent agent.
- Generate checksums and SBOM; require signed release packages before
  enterprise deployment.
- Document supported OS paths, permissions, retention behavior, evidence
  meanings, confidence, failure codes, and offline limitations.

**Acceptance and tests**

- End-to-end fixtures scan/import/report with no external connectivity and
  no commercial dependency.
- `go test ./...`, `python -m pytest`, and cross-language contract tests pass
  on Windows and Linux CI.
- Reports escape HTML, neutralize spreadsheet formulas in CSV, omit raw
  source/log/command-line content, and include evidence hashes/provenance.
- A fully successful scan with no findings differs from partial, failed,
  unsupported, and unscanned outcomes in JSON, HTML, CSV metadata, and exit
  status.
- Package install, execution, report output, and removal leave no permanent
  service or agent.

**Stop/rollback:** Withhold release on privacy, integrity, offline, signature,
or platform acceptance failure. Restore the previous CLI and verified SQLite
backup.

### Phase 7 — Enterprise and continuous-discovery extensions

**Owner roles:** Platform Owner, Security Owner, Operations Owner, Product
Owner.

**Potential work, each independently gated**

- Agentless SSH/WinRM and customer-managed orchestration tools.
- Read-only Defender, Intune, SCM, Git hosting, SIEM, registry, and
  container/Kubernetes connectors.
- Central Hub/API and PostgreSQL, local dashboard, notifications, and
  continuous scanning.
- Customer-isolated MSP assessments.
- Optional application source analysis or downstream AppCAT/Konveyor
  assessment.
- XLSX report output if the separate package/license/security decision passes.
- Reviewed licensing-intelligence and subscription renewal/exit planning.

**Mandatory entry gates**

- Identity and authorization model, principal-derived tenant IDs, scoped
  read-only credentials, OS credential storage, TLS/mTLS, audit events,
  retention/deletion, and threat model approved.
- Cross-tenant access-denial tests, authentication/authorization tests,
  connector failure tests, and data-minimization tests pass.
- Current source API, license, feature, and retention documentation is
  verified; no connector capability is assumed from a roadmap or marketing
  statement.
- Licensing rules have a named qualified reviewer and cited evidence before
  any exposure result is released.

**Stop/rollback:** Do not enable a service/connector/tenant feature if any
gate fails. Disable the feature, restore the prior deployment/database
backup, verify integrity and tenant boundaries, and retain audit evidence.

## 5. Requirements-to-phase traceability

| PRD requirement IDs | Delivery phase | Primary proof |
|---|---|---|
| FR-01–FR-06 | 2, 6 | OS fixtures, no-execution canary, end-to-end local scan |
| FR-07–FR-12 | 3, 5 | Knowledge-base schema and golden vendor/version/conflict fixtures |
| FR-13–FR-17 | 4 | Local repository/log fixtures, path/resource/privacy adversarial tests |
| FR-18–FR-19 | 1 | Invalid/duplicate/conflicting bundle import tests |
| FR-20–FR-23 | 5 | Correlation golden cases and coverage math fixtures |
| FR-24–FR-25 | 1, 6 | Deterministic JSON/HTML/CSV and output-injection tests |
| FR-26 | 7 | Adapter contract, auth, partial failure, and no-success-fallback tests |
| FR-27–FR-29 | 7 | Legal-review gate and identity/tenant security acceptance |

## 6. Verification strategy

### Product and contract checks

- Go unit tests: `go test ./...` from `Java Discovery IQ/go/collector`.
- Python unit/integration tests: `python -m pytest` from
  `Java Discovery IQ/python`.
- Contract tests: run shared fixtures from
  `Java Discovery IQ/tests/contract/` through the Go and Python validators
  with `python -m pytest ../tests/contract` from `Java Discovery IQ/python`;
  identical fixtures must have identical outcomes.
- Golden inventory tests: deterministic input bundles and knowledge-base
  versions produce stable classifications, links, and coverage reports.
- CLI contract tests: assert JSON result shape, output files, and exact exit
  codes for complete, partial, failed, rejected, storage-error, and canceled
  runs.
- End-to-end tests: offline scan/import/report from synthetic Windows/Linux
  fixtures; no network access, commercial API, AI, or permanent service.

### Required adversarial and fault cases

- Multiple distributions on one host; symlink aliases; missing `release`
  metadata; embedded JVM parent association; conflicting vendor metadata.
- Oracle JDBC/library on non-Oracle JDK; stopped container image; discarded
  build-stage artifact; Java application without source.
- Historical Oracle/Sun/vendor signatures in synthetic logs; unknown vendor;
  malformed timestamp; short-lived job; retention gap.
- Permission denied, missing root, unsupported platform, timeout,
  cancellation, and each configured byte/count/depth/time limit.
- Duplicate keys, unknown JSON fields/enums, unsupported schema version,
  invalid UUID/hash/timestamp, duplicate run ID, conflicting bundle hash,
  invalid UTF-8, out-of-root path, and symlink escape.
- Malicious instructions, shell metacharacters, HTML markup, CSV formula
  prefixes, embedded quotes/newlines, and oversized lines/files.
- Database crash/fault injection during import and migration; verify
  transaction rollback, backup restore, row counts, schema version, and
  `PRAGMA integrity_check`.

## 7. Rollout, migration, and rollback

1. Ship local-only previews first; no central service or connector is enabled
   by default.
2. Before a migration, create a SQLite online backup, run
   `PRAGMA integrity_check`, record backup SHA-256 and row counts for assets,
   runs, observations, evidence references, outcomes, and links.
3. Apply a forward-only migration in one transaction. If it fails, schema
   version differs, integrity check is not `ok`, or any recorded count
   decreases, stop release and restore the verified backup.
4. After restore, rerun `PRAGMA integrity_check`, compare the recorded row
   counts, verify schema version, and generate a smoke report from a known
   fixture. Do not resume rollout if any check fails; preserve the backup for
   operator recovery.
5. Keep the current and immediately previous evidence-bundle schema readable
   after the first schema upgrade. Unknown future versions are rejected
   explicitly.
6. Disable a faulty scanner/connector/rule independently; never delete
   observations as a rollback mechanism.

## 8. Risks and mitigations

| Risk | Mitigation / decision gate |
|---|---|
| Collector privilege or platform variability | Least privilege, explicit roots, typed per-scope outcomes, Windows/Linux fixtures |
| False vendor/version identification | Exact metadata first, confidence thresholds, unknown/conflicting states, golden tests |
| Reused dependency executes binaries or sends telemetry | Source review, isolated test environment, adapter gate, native fallback; reject unsafe execution |
| Sensitive source/log data is retained | Allowlisted fields, local extraction, bounded scan, no raw content retention, redaction tests |
| Resource exhaustion or traversal | Hard ceilings, root containment, no external symlink traversal, typed incomplete outcomes |
| Go/Python schema drift | Shared contract schemas/fixtures and cross-language CI |
| Local database migration loses inventory | Verified backup, forward-only transaction, row-count/integrity verification, restore rehearsal |
| Microsoft/customer product overlap or IP/conflict obligations | Independent review before commercialization; no confidential employer/customer material |
| Third-party distribution obligations | Exact version/transitive-license review before bundle; use freely redistributable and synthetic fixtures |
| MSP/central data exposure | Defer until authentication, authorization, tenant isolation, audit, and cross-tenant denial gates pass |

## 9. Deferred decisions and owners

| Decision | Owner | Required before |
|---|---|---|
| Appoint qualified licensing reviewer and approve licensing-rule sources | Product Owner | Licensing-intelligence implementation |
| Reevaluate source API, maintenance, release, and license status for each optional connector | Integration Owner + Security Reviewer | Each connector implementation/release |
| Select and approve an XLSX writer | Product Owner + Release/Security Reviewers | XLSX implementation |
| Approve macOS collector scope and fixtures | Collector Engineer + Product Owner | macOS implementation |
| Approve central identity, tenancy, retention, and deletion model | Platform/Security/Operations Owners | Hub/MSP implementation |
