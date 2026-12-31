# Java Discover IQ — Product Requirements Document

**Status:** Draft baseline

**Design:** [Approved technical/product design](../docs/designs/java-discover-iq.md)

**Last reviewed:** 2026-12-31

## 1. Product summary

Java Discover IQ is a vendor-neutral Java estate inventory and evidence
product. It discovers Java installations and usage, associates runtimes with
applications and repositories, reports discovery gaps, and provides
traceable evidence for assessment and migration planning.

The first usable release is an offline-capable local CLI for Windows and
Linux. It does not require a commercial service, permanent endpoint agent,
cloud connection, or AI model. A lightweight Go collector emits a versioned
evidence bundle; Python/Pydantic tooling validates and correlates evidence,
stores an inventory in SQLite, and produces JSON, HTML, and CSV reports.

Discover IQ is an evidence layer, not a software-removal tool, legal opinion,
or code-modernization platform. It reports potential Oracle Java exposure
with its evidence and confidence; it does not decide entitlement.

## 2. Problem and opportunity

The product problem and scope originate from the user-provided product brief
that requested an independent inventory across heterogeneous environments.
No separate repository ticket or product requirements file was supplied.
Accordingly, this PRD records requested outcomes and does not claim that a
specific existing product or customer environment has been independently
audited.

Enterprise inventories may contain different and incomplete views of Java:
installed runtimes, active JVM processes, embedded runtimes, application
artifacts, repositories, and historical execution evidence. An inventory
must show both what it found and which configured targets or sources it could
not scan. Otherwise, “not detected” can be mistaken for “not present.”

The opportunity is to consolidate first-party and customer-managed evidence
across vendors and environments, then make discovery confidence and remaining
gaps visible. Existing endpoint, security, repository, artifact, and
modernization products remain potential evidence sources or downstream
consumers.

## 3. Users and jobs to be done

| Persona | Job to be done |
|---|---|
| Java platform / operations engineer | Locate installed and running Java, identify embedded runtimes, and understand which systems need follow-up |
| Software asset manager / procurement analyst | Produce an evidence-backed inventory and identify potential commercial exposure without treating a runtime label as a legal conclusion |
| Enterprise architect / modernization lead | Connect applications, repositories, builds, and deployed runtimes to prioritize assessment and migration |
| Security / infrastructure team | Reuse existing read-only inventory sources, see inaccessible or unsupported assets, and avoid deploying another permanent agent |
| MSP assessment lead | Assess multiple customer estates with strict customer isolation in a later enterprise phase |

## 4. Product goals

1. Discover Java runtime installations, JVM execution, embedded runtimes,
   build artifacts, application/repository metadata, and historical usage.
2. Classify Java vendors and versions, including historical Java 5, 6, and 7,
   without guessing when evidence is missing or conflicting.
3. Correlate runtime, process, application, repository, artifact, and
   deployment evidence with explainable rules.
4. Measure coverage against an explicitly configured set of expected assets
   and sources, and distinguish a complete scan with no finding from a failed
   or incomplete scan.
5. Preserve evidence provenance, timestamps, hashes, collector/configuration
   versions, and confidence.
6. Provide an offline local MVP and keep remote, commercial, and cloud
   integrations optional.
7. Help customers plan potential Oracle subscription exposure, renewal, exit,
   and Java reintroduction prevention only through separately reviewed
   evidence/rule workflows.

## 5. Non-goals

- Installing a permanent endpoint agent or changing/removing Java software.
- Executing Java binaries, build scripts, repository hooks, or imported
  content as part of discovery.
- Storing source code or raw application log payloads by default.
- Determining legal entitlement or replacing customer legal/procurement
  review.
- Replacing endpoint management, vulnerability management, SBOM, SIEM,
  repository, or application modernization products.
- Requiring Microsoft, Oracle, or another vendor's cloud, commercial API, or
  AI model.
- Delivering central hosting, continuous monitoring, Kubernetes/registry
  scanning, or MSP tenancy in the first usable release.

## 6. Product architecture

| Component | Responsibility | Initial delivery |
|---|---|---|
| Discover IQ Collector | Read-only host discovery and versioned evidence bundles | Go executable, invoked locally and removed after execution |
| Discover IQ Connectors | Import customer-managed inventory, security, repository, container, Kubernetes, and log sources | Adapter interfaces only; integrations are later and optional |
| Discover IQ Hub | Coordinate scans, validate/import evidence, and maintain inventory | Local Python CLI + SQLite; central API/PostgreSQL later |
| Discover IQ Intelligence | Distribution classification, evidence correlation, confidence, and coverage | Deterministic versioned rules in the local product |
| Discover IQ Console | Inventory, dashboards, reports, and configuration | CLI summaries and HTML/JSON/CSV reports first; local dashboard later |

The collector and intelligence layer exchange a strict `EvidenceBundleV1`
contract. The approved design defines its fields, source/outcome enums,
hashing, scan configuration, SQLite schema, import idempotency, and failure
semantics. Future connectors must map into the same evidence model rather
than creating a second inventory format.

## 7. Functional requirements

### 7.1 Native discovery

| ID | Requirement | Acceptance outcome |
|---|---|---|
| FR-01 | Perform local, read-only discovery on Windows and Linux using explicitly configured/default scan roots | Every requested scope returns a complete, partial, failed, skipped, or unsupported outcome |
| FR-02 | Discover Java launchers, JVM libraries (`jvm.dll`, `libjvm.so` and macOS equivalent in a later platform phase), release metadata, package metadata, processes, and service configuration where permitted | Evidence identifies the source and scan scope; permission failures are reported as gaps |
| FR-03 | Identify embedded Java runtimes and preserve parent-application evidence where directly observable | No automatic removal or change is performed |
| FR-04 | Distinguish installed runtime, active process, build dependency/artifact, container image/runtime, dormant installation, historical execution, and unknown workload | Each record has an evidence type and observation/status; categories are not conflated |
| FR-05 | Deduplicate symbolic links and repeated paths using OS file identity where available, otherwise normalized path plus version | Duplicate fixtures yield one installation with all relevant evidence references |
| FR-06 | Never execute discovered Java binaries or source/build/log/import content | A canary executable is never launched by any scan or import path |

### 7.2 Distribution intelligence

| ID | Requirement | Acceptance outcome |
|---|---|---|
| FR-07 | Maintain a versioned, independently updatable distribution knowledge base | Each classification records knowledge-base version and matching rule IDs |
| FR-08 | Identify required distributions: Oracle JDK, Oracle OpenJDK, historical Sun Java, Eclipse Temurin, AdoptOpenJDK, Microsoft Build of OpenJDK, Amazon Corretto, Azul Zulu, Azul Prime, BellSoft Liberica, Red Hat OpenJDK, IBM Java, IBM Semeru, GraalVM, SAP SapMachine, and unknown/custom builds | Golden fixtures cover each required vendor family and return unknown/conflicting rather than guessing |
| FR-09 | Support optional Alibaba Dragonwell and Tencent Kona signatures | Optional entries are independently enabled and tested |
| FR-10 | Preserve exact version strings and normalize Java 5, 6, 7, and modern major versions | Legacy `1.x` forms are normalized without losing update/build suffixes |
| FR-11 | Keep licensing metadata and rules separate from runtime identification | A Java library/JDBC driver published by Oracle does not alone classify the installed runtime as Oracle JDK |
| FR-12 | Express confidence as high, medium, low, or conflicting based on explicit evidence classes | Two independent direct signals are high; one direct signal is medium; path/name heuristic is low; conflicting direct signals remain conflicting |

### 7.3 Repository, artifact, and historical evidence

| ID | Requirement | Acceptance outcome |
|---|---|---|
| FR-13 | Scan explicitly configured local repository roots without network access or executing Git/build commands | Maven/Gradle and deployment manifests are read-only; paths outside configured roots are rejected |
| FR-14 | Support MVP files `pom.xml`, Gradle build/settings files and lockfiles, Maven wrapper properties, Dockerfiles, and Kubernetes YAML manifests | Golden fixtures identify coordinates, Java version/build requirements, and deployment references without retaining file contents |
| FR-15 | Scan explicitly configured UTF-8 `.log`, `.txt`, and JSONL files for versioned historical Java signatures | Store signature IDs, recognized timestamps, evidence hashes/references, and counts; never store raw lines |
| FR-16 | Bound repository and log scanning by configurable size, count, depth, and run-time limits | Reaching a limit yields an explicit incomplete outcome and coverage gap |
| FR-17 | Support Java source AST/static analysis through optional future adapters | Source analysis is not required for the MVP and does not retain source content |

### 7.4 Evidence, correlation, and coverage

| ID | Requirement | Acceptance outcome |
|---|---|---|
| FR-18 | Import and validate versioned JSON evidence bundles | Malformed/unsupported bundles are rejected with typed issues; database writes are atomic |
| FR-19 | Make repeat imports idempotent by `(run_id, bundle_sha256)` and reject a conflicting replay of one run ID | Reimport returns `already_imported`; a changed hash with same run ID returns a typed conflict |
| FR-20 | Correlate installations, processes, applications, repository coordinates, artifacts, and deployments only on defined evidence links | Every link includes rule ID, source observations, confidence, and knowledge-base version |
| FR-21 | Report expected, complete, partial, failed, and unscanned assets/sources | The coverage denominator is the configured expected-object list; zero expected objects produce a null rate |
| FR-22 | Distinguish coverage from installation prevalence | Reports state that the rate measures configured discovery objects, not the percentage of all Java installations found |
| FR-23 | Represent typed gaps including authentication/permission failure, network/source unavailable, unsupported OS, filesystem denial, timeout, inaccessible repository, retention exceeded, registry unavailable, unknown vendor/owner, conflict, and resource limit | Each gap maps to a scan outcome and appears in reports |

### 7.5 Reports, integrations, and commercial intelligence

| ID | Requirement | Acceptance outcome |
|---|---|---|
| FR-24 | Export local inventory to JSON, HTML, and CSV | Export is deterministic for the same snapshot; HTML escapes content and CSV neutralizes formula-significant values |
| FR-25 | Defer XLSX until a separate exporter dependency/license/security review | CSV is the initial spreadsheet-compatible output |
| FR-26 | Import optional customer-managed sources through read-only adapters | An absent/failing adapter never produces a success-shaped empty inventory |
| FR-27 | Produce potential Oracle Java exposure and subscription renewal/exit evidence in a later reviewed phase | Output cites evidence, assumptions, confidence, and review status; no legal entitlement assertion |
| FR-28 | Support continuous prevention of Oracle Java reintroduction in a later phase | Notifications are based on explicit policy and traceable observations; no automatic removal |
| FR-29 | Support MSP multi-customer assessments only after identity, authorization, tenant-isolation, retention, and audit controls pass | Cross-customer access tests fail closed |

## 8. Discovery methods and roadmap boundary

| Method | MVP | Later capability |
|---|---:|---|
| Local Windows/Linux execution | Yes | macOS after its own platform/fixture gate |
| Offline JSON evidence import | Yes | Signed manifests and enterprise distribution controls |
| Local repository and log paths | Yes | Git hosting and centralized log APIs |
| Remote SSH/WinRM | No | Optional, authorized remote orchestration |
| Existing management/security tools | No | Optional Intune, SCCM, SSM, Ansible, Defender, osquery, or Fleet adapters after source/API review |
| Container images and Kubernetes | No | Optional read-only image/cluster discovery |
| Central hub and PostgreSQL | No | Separate hosted/customer-managed phase |
| Dashboard and MSP tenancy | No | Later, after security gates |

The product is positioned as complementary to Microsoft/GitHub modernization
tools: Discover IQ establishes inventory and evidence before a customer
chooses assessment or migration tooling. Microsoft and GitHub products named
in the supplied brief are integration/competitive candidates, not mandatory
dependencies. Their current APIs, retention, licensing, and capabilities
must be checked against primary documentation before being described as
product facts.

### Microsoft/GitHub portfolio evaluation list

The following names and possible overlaps come from the supplied brief. Apart
from the sourced candidates in §11, this table is an evaluation queue, not a
verified capability matrix.

| Product/area named in brief | Proposed Discover IQ treatment |
|---|---|
| Defender Vulnerability Management, Defender XDR | Potential existing endpoint/software/process evidence; optional read-only connector after current schema/API/license review |
| Intune, SCCM, SSM, Ansible | Optional customer-managed asset inventory/scan orchestration sources |
| Azure Migrate, Azure Monitor, Application Insights | Potential migration or telemetry evidence; optional import only |
| GitHub Advanced Security and GitHub repository APIs | Optional repository/dependency evidence; not required for local scanning |
| Microsoft Sentinel and other SIEMs | Optional historical log data sources; local log scanning remains available offline |
| GitHub Copilot modernization, AppCAT/Konveyor | Downstream assessment/remediation tools; Discover IQ focuses on inventory, evidence, coverage, and potential exposure |

No product is required for Java discovery to work. Connector owners must
verify data fields, licensing, authentication scopes, retention, and tenant
boundaries against current vendor documentation before implementation.

### Release sequence

| Milestone | Capability |
|---|---|
| v0.1 | Local CLI, Go collector, versioned bundle, SQLite foundation |
| v0.2 | Required distribution knowledge base and optional artifact/SBOM adapter |
| v0.3 | Local repository and historical log discovery |
| v0.4 | Evidence correlation, coverage/confidence, JSON/HTML/CSV reports; first usable local MVP |
| v0.5 | Optional remote SSH/WinRM orchestration |
| v0.6 | Optional endpoint, security, repository, and log connectors |
| v0.7 | Local dashboard and expanded evidence reporting |
| v0.8 | Continuous discovery, reintroduction notifications, and policy controls |
| v1.0 | Packaged enterprise release after security, support, legal/IP, licensing, and distribution gates |

## 9. Non-functional requirements

| Area | Requirement |
|---|---|
| Deployment | Offline-first; no required cloud, commercial API, AI, or permanent agent |
| Safety | Read-only and least privilege; no discovered binary/script execution; symlinks may not escape configured roots |
| Privacy | No credentials, raw command lines, source content, or raw logs by default; hostname collection is opt-in |
| Integrity | SHA-256 for bundles/evidence; collector version, config hash, timestamp, rule version, and provenance recorded |
| Accuracy | Unknown/conflicting are first-class; no silent fallback to a guessed vendor/version |
| Performance | Configurable limits: 64 MiB/50,000 observations per bundle; 100,000 files/1 GiB per repository; 16 MiB per log, 256 MiB aggregate, 64 KiB per line; 64 path levels; 15-minute default scan with a two-hour ceiling |
| Resilience | Partial scope results survive other scope failures; imports are transactional/idempotent; invalid input and storage failures are explicit |
| Compatibility | Versioned Go/Python JSON contract; initial v1 import, then current+previous schema support from first schema upgrade |
| Reporting | HTML escaping and CSV formula-injection protection; no raw source/log payload export |
| Maintainability | Versioned distribution/signature knowledge base; separate licensing rules; optional dependencies behind adapters |
| Enterprise security | Before central/MSP phases: authenticated identity, least-privilege authorization, scoped credentials, TLS/mTLS, audit, tenant isolation, retention/deletion, and cross-tenant denial tests |

## 10. Evidence and confidence policy

Every observation records its target, collection time, collector/config
version, source kind, confidence, and evidence references. Evidence locators
are redacted and root-relative; SHA-256 hashes do not substitute for
authenticity or legal review.

Runtime identification prioritizes explicit Java release properties and
package records. Two agreeing independent direct signals are high confidence;
one direct signal is medium; path/name heuristics alone are low; contradictory
direct signals remain conflicting. Application ownership requires direct
executable-path, parent-process, service-configuration, or artifact-hash
evidence. A shared host or matching display name alone is not enough.

For coverage, an asset is complete only if every required configured scope
completes. Partial, failed, skipped, unsupported, and unscanned counts remain
separate. “No Java found” is valid only after the configured required scopes
complete.

## 11. Candidate components and competitive context

Primary-source checks below were performed on 2026-12-31. They are bounded
evaluation findings, not approval for bundling or deployment.

| Candidate | Verified overlap | Product decision |
|---|---|---|
| [JFind](https://github.com/petrarca/jfind) | MIT runtime-file discovery on Windows/Linux/macOS; its evaluator executes discovered Java binaries and it does not provide application correlation | Evaluate techniques only; do not run the original evaluation path on customer hosts. Reuse requires execution removed/disabled and tested |
| [Syft](https://github.com/anchore/syft) | Apache-2.0 SBOM and Java archive/package cataloging; not live JVM process discovery | Optional artifact adapter after accuracy, performance, security, and version/license gate |
| [Azure Discover Java Apps](https://github.com/Azure/discover-java-apps) | MIT SSH discovery centered on Spring applications on Linux; the latest visible release was v0.0.9 in May 2023 and current maintenance was not verified | Optional technique/source; not the cross-platform inventory engine |
| [osquery](https://github.com/osquery/osquery) | Generic process/port inventory that can provide runtime observations; not a Java classifier | Optional customer-managed connector; dual Apache-2.0/GPL-2.0-only license choice requires distribution review |
| [AppCAT for Java](https://learn.microsoft.com/en-us/azure/migrate/appcat/java?view=migrate) | Microsoft preview documentation describes source/binary static application analysis and migration assessment; telemetry is collected by default | Optional downstream assessment only; complete v7 distribution license is unverified, so it is not bundled or required |
| [Konveyor Kantra](https://github.com/konveyor/kantra) | Apache-2.0 upstream application-analysis option | Optional assessment adapter after exact-version/transitive-license review |

Sources: [JFind scanner](https://github.com/petrarca/jfind/blob/main/scanner/README.md),
[JFind evaluation path](https://github.com/petrarca/jfind/blob/main/scanner/java_finder.go#L55-L69),
[JFind license](https://github.com/petrarca/jfind/blob/main/LICENSE),
[Syft overview](https://github.com/anchore/syft/blob/main/README.md),
[Syft Java cataloger](https://github.com/anchore/syft/blob/main/syft/pkg/cataloger/java/cataloger.go#L20-L42),
[Syft license](https://github.com/anchore/syft/blob/main/LICENSE),
[Azure Discover Java Apps README/limitations](https://github.com/Azure/discover-java-apps/blob/main/README.md),
[Azure Discover Java Apps releases](https://github.com/Azure/discover-java-apps/releases),
[osquery license](https://github.com/osquery/osquery/blob/master/LICENSE),
[osquery process schema](https://github.com/osquery/osquery/blob/master/specs/processes.table),
[AppCAT documentation](https://github.com/MicrosoftDocs/azure-docs/blob/main/articles/migrate/appcat/java-preview.md),
[Kantra README/license](https://github.com/konveyor/kantra).

## 12. Success measures

- Every configured scan scope has an explicit outcome and every finding has a
  traceable evidence reference.
- Golden fixtures cover every required vendor family and historical Java 5/6/7
  version normalization; unknown/conflicting cases remain explicit.
- Contract tests show Go and Python agree on valid/invalid bundle and config
  fixtures.
- Coverage reports distinguish complete, partial, failed, unsupported,
  inaccessible, and unscanned objects.
- Offline end-to-end assessment completes from local scan/import through
  JSON/HTML/CSV report with network disabled.
- Security test cases prove no execution of discovered content, no path
  traversal, bounded resource use, no raw source/log retention, and safe
  HTML/CSV output.
- Accuracy thresholds for classification are established against curated
  fixtures before any customer estate claim; the product does not claim
  enterprise-wide recall from configured-scope coverage.

## 13. Risks and governance

| Risk | Mitigation |
|---|---|
| Permission/platform variance creates blind spots | Report per-scope failures and keep configured coverage denominator visible |
| Vendor heuristics overstate certainty | Retain evidence, confidence, unknown, and conflict states |
| Third-party tool changes or licensing create obligations | Pin evaluated versions; review source, license, transitive terms, and security before adoption and release |
| Logs/repositories contain secrets or malicious instructions | Local parsing, field allowlists, bounded input, redaction, no execution, no raw content retention |
| False application ownership or runtime correlation | Require direct evidence and explainable links; keep uncertain links reviewable |
| Commercial overlap, outside-business, or intellectual-property obligations | Obtain independent legal/IP and product-overlap review before commercialization; do not use confidential employer/customer material |
| Proprietary runtime fixtures create redistribution risk | Use freely redistributable distributions and synthetic metadata; do not bundle restricted Oracle binaries without appropriate rights |
| Central/MSP features expose customer data | Defer until identity, authorization, tenancy, retention, and audit gates pass |

## 14. Open product gate

The Product Owner must appoint a qualified legal/licensing reviewer before
licensing-intelligence rules are authored or released. This does not block
the offline inventory MVP. Until the gate is met, Discover IQ reports
potential exposure and evidence only and makes no entitlement conclusion.
