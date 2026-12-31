# Java Discover IQ design review

## Reviewer status

The design was approved by @RuairiSpain on 2026-12-31 after two review
rounds. No third round was run; remaining provenance and future legal-review
gates are documented below. The reviewers assessed the technical/product
design; the PRD and implementation plan were checked for consistency and
traceability but were not separately agent-reviewed.

| Reviewer | Round 1 | Round 2 |
|---|---|---|
| `egm-design-critic` | completed | completed |
| `egm-codebase-fit` | completed | completed |
| `egm-implementation-readiness` | completed | completed |
| `egm-clarity-reviewer` | completed | completed |
| `egm-zoom-out` | completed | completed |
| `egm-security-reviewer` (DESIGN) | completed | completed |

## Blocker

No blocker remains after the second review round.

| Finding | Raised by | Resolution |
|---|---|---|
| The original draft left the evidence envelope, observation/outcome types, serialization, and persistence behavior conceptual. | Clarity reviewer | Resolved in `java-discover-iq.md` §Versioned evidence contract, §Scan configuration and CLI contract, §Knowledge-base and rule contract, and §Local inventory schema and behavior. The document now defines v1 fields/enums, hashing, asset identity, SQLite entities, idempotency, typed results, errors, and exit codes. The user accepted the contract approach. |

## Major

| Finding | Raised by | Resolution |
|---|---|---|
| The problem has no repository ticket, product brief file, or reproducible repository failure to cite. | Design critic, codebase-fit, implementation-readiness, clarity reviewer, zoom-out | Partially resolved as a greenfield limitation: the design attributes requirements to the user's supplied brief, states that no separate repository requirement source was provided, and makes no claim that existing code is defective. Repository context is cited at `AGENTS.md:3-5` and `docs/egm/design-standard.md:11-21`. No independent repository evidence can be added without inventing a source. |
| Asset identity, config inputs, cross-language types, and collision behavior were underspecified. | Design critic, codebase-fit, implementation-readiness, clarity reviewer, zoom-out, security reviewer | Resolved: `asset_id` is a persistent/generated or customer-supplied UUIDv4; no OS fingerprint is collected or used; the typed `ScanConfigV1` and CLI precedence are defined; the same exact config bytes cross the Go/Python boundary; import and identity behavior are explicit. |
| Knowledge-base formats, historical signature IDs, confidence rules, correlation evidence, and CLI statuses were not deterministic. | Design critic, codebase-fit, implementation-readiness, clarity reviewer | Resolved: versioned rule/distribution structures, bounded matcher semantics, stable `rule_id`-based signature IDs, direct-vs-heuristic evidence classes, conflict behavior, `ScanOutcomeV1`, coverage states, result fields, and exit codes are specified. |
| SQLite schema constraints, import idempotency, resource limits, path containment, input validation, redaction, and output encoding were incomplete. | Design critic, codebase-fit, implementation-readiness, clarity reviewer, security reviewer | Resolved in the design: typed tables/keys/enums/indexes, atomic transactions, hash semantics, configurable defaults/hard ceilings, root containment, strict parsing, no raw source/log retention, HTML escaping, and CSV formula protection are specified. |
| Rollout, migration, rollback triggers, restore verification, performance limits, and future tenant/security controls were missing. | Design critic, codebase-fit, implementation-readiness, zoom-out, security reviewer | Resolved: phases now name owner roles, exit gates, and stop/rollback conditions; migration uses verified backups and forward-only transactions; rollback checks integrity/counts and runs a smoke report; future central/MSP phases require authenticated identity, least privilege, scoped credentials, TLS, audit, tenant isolation, retention, and cross-tenant denial tests. |
| Acceptance criteria combined independent concerns or referenced unnamed procedures. | Design critic, codebase-fit, implementation-readiness, clarity reviewer | Resolved by splitting criteria into independently checkable document outcomes and naming the manual check or future test/golden-case matrix for each. The implementation plan will hold the requirement-to-gate map and exact future test commands. |
| The Change list omitted action verbs and appeared to imply unlisted ADRs or product source files. | Codebase-fit, implementation-readiness, clarity reviewer | Resolved: the list distinguishes existing design/review files to modify from the two requested product documents to create. Phase decisions live in the implementation-plan decision register; implementation source/test paths are planned there, not changed in this documentation task. |

## Nit

| Finding | Raised by | Resolution |
|---|---|---|
| Required section order and heading levels were inconsistent. | Clarity reviewer, zoom-out | Resolved: `Alternatives considered` precedes the top-level `Change list`, following the design standard. |
| `EGM`/`MSP` or other terms were not expanded. | Clarity reviewer | Resolved: EGM is no longer used as an unexplained product term; MSP is expanded at first use. |
| Existing Python/SQLite patterns in `hve-audit` might be reusable. | Codebase-fit | Considered: strict validation, timezone-aware dates, deterministic JSON, and transaction patterns are cited as examples; Discover IQ defines its own schema and does not depend on the HVE Audit subproject. |
| Review file and other paths were not marked create versus modify. | Codebase-fit, implementation-readiness | Resolved: the design Change list explicitly labels each path as `Modify` or `Create`. |

## User decisions recorded

| Decision | User choice | Reason recorded in design |
|---|---|---|
| Product scope and architecture | Full long-term product PRD; MVP-first plan; Go collector with Python/Pydantic orchestration; gate JFind/Syft adoption | Preserve the full product vision while proving offline local discovery before platform services |
| Repository and log scope | Explicitly configured local roots and Maven/Gradle/deployment metadata plus UTF-8 `.log`, `.txt`, and JSONL; remote connectors later | Keep the first usable release offline and minimize data exposure |
| Spreadsheet output | CSV first; defer XLSX | Avoid an exporter dependency until its license/security review |
| Scan/import resource limits | Use the proposed configurable defaults and root containment | Stop safely and report incomplete coverage rather than silently truncating |
| Inventory migration and rollback | Versioned bundles, verified pre-migration backup, forward-only transaction, restore prior CLI/database on rollback | Prevent silent loss or corruption of inventory |

## External-source verification

- A research agent checked first-party project/documentation sources on
  2026-12-31 for JFind, Syft, Azure Discover Java Apps, osquery, AppCAT, and
  Konveyor. The design includes bounded claims and direct source links;
  production fitness, accuracy, current support commitments, and commercial
  suitability remain phase-gated.
- AppCAT's complete distribution license was not verified and is explicitly
  not treated as an MVP dependency.
- Candidate maintenance dates are volatile and are not presented as support
  commitments.

## Remaining limitation

The supplied user brief is the only source for the product problem statement;
no repository ticket or product requirements file was provided. The design
keeps that provenance explicit and avoids claiming a repository defect. The
Product Owner must appoint a legal/licensing reviewer before the later
licensing-intelligence phase; this gate does not block the inventory MVP.
