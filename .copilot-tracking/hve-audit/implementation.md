# HVE Audit IQ implementation tracking

## Scope and implementation choices

- Implement the six-phase roadmap on the active HVE Audit feature branch.
- Use a Python 3.12+ CLI with Pydantic and PyYAML; pin resolutions in the
  project lockfile. GitHub credentials are supplied externally through
  environment variables and must never be written to archive or logs.
- Keep core operations testable through local storage and mocked GitHub calls.
  The remote adapter uses GitHub REST/Git Database APIs; source repositories
  remain the enforcement point through reusable workflow/check contracts.
- Keep AI/FinOps and other licensed integrations optional. The investigation
  interface is read-only and reports provenance and uncertainty.
- Use conservative retention defaults and require explicit confirmation before
  destructive remote pruning.

## Risks, doubts, and mitigations

| Risk or design weakness | Mitigation / current decision |
|---|---|
| A token with repository-creation rights is required to provision audit repositories; code cannot create or install the customer's GitHub App. | Require an externally issued token, document the minimum permissions, never persist it, and fail with an actionable error when unavailable. |
| Pattern-based secret scanning cannot guarantee detection of all credentials, PII, or customer-specific sensitive data. | Use path exclusions plus known credential patterns and entropy checks; fail closed on suspicious content and document that source exposure may already have occurred. |
| Removing evidence files from a Git branch does not erase their historical Git objects. | Make retention preview explicit about history behavior; use time-partitioned audit repositories for enforceable deletion and require explicit confirmation before deleting an expired repository. |
| GitHub product APIs and Copilot usage metrics depend on organization licensing and permissions. | Integrations are optional; disabled/unavailable data is represented as unavailable, never as zero or fabricated. |
| A generative investigation agent would introduce data-egress and false-causality risks. | Implement a read-only, deterministic historical search/report interface first; do not send archive contents to an LLM. |
| GitHub review events prove a review event, not that an approver reviewed a particular content hash unless the hash is bound into the recorded approval. | Bind approval records to the artifact hash and source commit; label unsupported historical approvals as unverified. |
| HVE Core's RPI skill is not active in this session. | Follow the repository lifecycle manually; do not claim RPI/review skills ran. |
| The dedicated dependency-advisory and secret-scanning tools were not exposed in this environment. | Queried GitHub's public Advisory Database API for selected package versions; perform local credential-pattern checks and report that these are not a substitute for the unavailable scanners. |
| Organization onboarding is scheduled polling, not an instantaneous repository-created event; no GitHub App installer or protected reusable merge guard is shipped. | Provide a workflow template for daily discovery, use an externally controlled org token, and do not claim server-side merge enforcement. |
| Exception records have an approval-shaped schema but there is no verified request/approval event flow. | Do not add a CLI command that lets an operator self-assert an approver. Exception creation remains unavailable until a GitHub-authenticated approval event can be bound to the change and exception content. |
| Remote retention can delete only entire expired time partitions; scheduled retention is not active. | CLI preview/prune require exact repository confirmation; do not imply scheduled retention is active. |
| Local SQLite metadata has no schema migration/version table. | Documented backup/upgrade limitation; add a migration framework before promising upgrades across incompatible schema revisions. |
| HVE Audit is not yet a centrally hosted multi-tenant control plane; tenant isolation is enforced in local records, but independent local stores and GitHub permissions determine the practical trust boundary. | Keep tenant identifiers in all local data access paths; organization-wide deployment and cross-organization authorization require a separately reviewed GitHub App/control-plane design. |
| The test suite verifies core safety contracts but does not yet include live GitHub end-to-end coverage or a full adversarial/fault-injection matrix. | Keep GitHub calls mocked in unit tests; add integration tests in a disposable private organization before production rollout. |

## Dependency review record

Resolved current PyPI versions before adding dependencies and queried GitHub
Advisory Database for each selected version: `pydantic 2.14.4`, `PyYAML 6.0.5`,
`hatchling 1.33.0`, `pytest 9.2.0`, and `ruff 0.17.8`. The API queries returned
no matching advisories for those versions at review time. Lock exact resolver
results and re-run dependency review when versions change.

## Review findings resolved

- Fresh traceability sync now fetches GitHub reviews. Approval validation
  requires configured role membership, binds records to evidence hashes, and
  considers only each reviewer's latest event. Recovery creates a distinct
  snapshot containing authenticated approvals before remote upload.
- Remote archive retries now verify object bytes even when the matching
  manifest already exists, repair missing objects, and refuse corrupted
  objects.
- Validation cannot accept exceptions without an evidence hash or with a
  future approval timestamp/overdue required follow-up. Retention deletion
  independently excludes protected snapshots.
- Follow-up review fixes include stable archive names for long source names,
  merge-base changed-file comparison, quoted credential redaction,
  authoritative review states including dismissed reviews, snapshot-specific
  recovery policy, PR base-SHA enforcement, exact evidence filename
  classification, snapshot-keyed reporting, and review-status reconciliation.
- Review hardening: mutable protection is persisted in remote manifests and
  checked again before partition deletion; local object publication and
  garbage collection serialize through the SQLite write lock. Remote listing
  limits fail closed, and remote deletion revalidates current manifests and PR
  state. GitHub has no atomic compare-and-delete operation for repositories,
  so a protection change in the final interval between revalidation and
  deletion remains a platform-level race.
- PR-linked local snapshots are excluded from pruning unless current PR state
  is explicitly fetched with `--verify-pr-status`; unknown status is protected.
  Remote pruning requires a successful current PR query.
- Human approval cannot be satisfied by an artifact filename or free-form
  approval text; approval requirements are satisfied only by authorized,
  hash-bound GitHub review records.
- Final follow-up fixes persist provisioned audit-repository mappings through
  recovery, prevent offboarded repositories from uploading or retrying, serialize
  local object publication with garbage collection, and record explicit
  profile-conditional reviewed/test SHA requirements. CI also parses the
  project TOML configuration.

## Phase status

- Phase 0: package, Pydantic contracts, generated schemas, policy loader,
  lockfile, CLI, tests, and CI checks implemented.
- Phase 1: sanitization, content-addressed snapshots, private GitHub repository
  provisioning/archive service, organization repository discovery, scheduled
  onboarding template, and freshness validation implemented. Instant
  repository-created-event onboarding and protected server-side merge checks
  remain deployment/control-plane work.
- Phase 2: profile resolution, policy inheritance/override controls,
  local/remote retention services, protection, and validation are implemented.
  Exception approval workflow and scheduled remote retention remain
  incomplete.
- Phase 3: GitHub review, issue, Actions, release, and security-finding
  traceability services are implemented where authorized APIs provide data.
  GitHub Projects, CODEOWNERS/rulesets, audit-log export, and Azure DevOps are
  not implemented.
- Phase 4: operator CLI, local retry/reconciliation, historical restore, and
  diagnostics are implemented. Permission-drift detection and remote
  reconciliation scheduling remain incomplete.
- Phase 5: aggregate JSON reporting and deterministic local historical search
  are implemented. A hosted dashboard and generative investigation agent are
  intentionally not represented as delivered.
- Phase 6: aggregate Copilot usage summarization is available when authorized
  metric records are supplied; cost data is not available from that API.
  Multi-organization administration remains a deployment-level design.
