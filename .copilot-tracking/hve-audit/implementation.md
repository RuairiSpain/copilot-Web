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
| A model-assisted investigation can expose sensitive evidence or overstate correlation. | The agent prompt is read-only and requires citations, but it is not an access-control boundary. Use only with authorized local evidence and an organization-approved model/data flow; deterministic CLI search remains available without an LLM. |
| GitHub review events prove a review event, not that an approver reviewed a particular content hash unless the hash is bound into the recorded approval. | Bind approval records to the artifact hash and source commit; label unsupported historical approvals as unverified. |
| HVE Core's RPI skill is not active in this session. | Follow the repository lifecycle manually; do not claim RPI/review skills ran. |
| The dedicated dependency-advisory and secret-scanning tools were not exposed in this environment. | Queried GitHub's public Advisory Database API for selected package versions; perform local credential-pattern checks and report that these are not a substitute for the unavailable scanners. |
| Repository-created events need a trusted webhook relay; GitHub Actions cannot subscribe directly to organization webhooks. | The onboarding workflow accepts a verified `repository_dispatch`; App installation, signature verification, relay hosting, and dispatch credentials remain external. Daily polling remains a fallback. |
| Exception review events do not record PR-body content, so a mutable description is not an approval artifact. | Requests must be sanitized committed JSON at an exact tracking path; the archived hash must match an authorized review commit whose application tree equals the final PR tree. This permits tracking-only cleanup while rejecting code/request changes. |
| GitHub does not provide atomic compare-and-delete for repositories, and remote retention can only remove whole time partitions. | Scheduled sweep re-reads manifests and current PR state immediately before delete, but a final platform-level race remains. The scheduler requires an administrator-controlled delete-capable token. |
| Scheduled recovery cannot see local SQLite state from an ephemeral GitHub-hosted runner. | Archive publication is a single Git commit and can be retried by rerunning the merge-guard job. The reconciliation template requires a persistent self-hosted runner and the same `HVE_AUDIT_HOME`; it is not a hosted multi-tenant service. |
| Secret-backed merge-guard jobs do not receive repository secrets for fork-originated `pull_request` events. | Keep the centrally required workflow on `pull_request`; do not switch to `pull_request_target`. Fork PRs need a separately reviewed trusted App/relay archive path or must remain outside this secret-backed required merge path. |
| Scheduled remote retention does not reconstruct each source repository's policy overrides. | Apply an organization policy at least as protective as all scanned repositories; implement source-specific policy resolution before relying on different repository retention durations. |
| Hosted workflow SQLite state cannot preserve offboarding across ephemeral runs. | Write the durable `hve-audit-offboarded` repository topic before local state; onboarding, discovery, and merge enforcement query GitHub topics. Removing this topic is an administrator-controlled re-onboarding operation. |
| Generic HVE Audit cannot know each application's test command or invoke an organization-specific HVE Core review without a trusted integration. | The centrally pinned required workflow calls protected `scripts/run-tests` and `scripts/hve-review` commands. Missing scripts fail closed; organizations must provide and protect these commands in their governance repository before enabling enforcement. Neither command receives archive credentials. |
| Local SQLite metadata has no schema migration/version table. | Documented backup/upgrade limitation; add a migration framework before promising upgrades across incompatible schema revisions. |
| HVE Audit is not a centrally hosted multi-tenant control plane; tenant isolation is enforced in local records, but independent local stores and GitHub permissions determine the practical trust boundary. | Keep tenant identifiers in all local data access paths; cross-organization authorization, policy inheritance, and central operations require a separately reviewed GitHub App/control-plane design. |
| Static dashboards and investigator prompts do not provide hosting or access control. | Dashboard generation consumes the caller's local store; publish only to an appropriately restricted destination. The investigator prompt cannot enforce repository or tenant permissions. |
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
- Onboarding dispatch now leaves offboarded repositories disabled, and recurring
  discovery preserves the original onboarding timestamp. Workflow actions are
  pinned to immutable upstream commits rather than mutable major-version tags.
- PR #100 review follow-up: canonical exception request files are read outside
  artifact globs and must be changed in the PR, bound to repository/PR identity,
  and approved from a tree-matching review commit. Comment-only reviews are
  ignored; dismissals/change requests revoke approval, while later cleanup
  approvals do not erase a still-valid request approval.
- PR #100 review follow-up: merge guard now reads repository policy from the
  PR base, checks durable offboarding state, and uses an event-driven centrally
  pinned required workflow with protected test/review jobs, review-event
  reruns, and stale-run cancellation. Source jobs receive no archive
  credentials; a non-persisted read-only policy token is used only to check
  out protected governance code. Organization-level rulesets enforce the
  workflow and strict status checks.
- PR #100 review follow-up: retention verifies repository identity before
  treating a missing snapshots directory as an empty partition, requires
  explicit merge status, and preserves failed/operational retention categories.
  Recovery fetches and verifies each pending PR's recorded head and refreshes
  approvals before validating that exact commit.
- PR #100 second follow-up: base-revision policy reads distinguish an absent
  file from Git failures; fresh-store onboarding checks the durable offboarding
  topic and requires explicit re-onboarding; archived/fork registrations can
  be offboarded locally. Exception cleanup history is read from PR file history,
  revocations invalidate earlier approvals, final revisions hash the PR commit,
  and reconciliation catches Git/API/value failures per operation. Rulesets fetch
  full organization ruleset details, require explicit review-thread resolution,
  and use the actual evidence job name. The merge template removes unsupported
  review triggers, adds merge-group revalidation, and passes trusted work-item,
  impact, and HVE version values.

## Phase status

- Phase 0: package, Pydantic contracts, generated schemas, policy loader,
  lockfile, CLI, tests, and CI checks implemented.
- Phase 1: sanitization, content-addressed snapshots, private GitHub repository
  provisioning/archive service, organization discovery, repository-created
  dispatch workflow, freshness validation, centrally required merge guard, and pinned
  required-workflow ruleset provisioning implemented. App webhook relay and
  organization-side ruleset activation remain deployment work.
- Phase 2: profile resolution, policy inheritance/override controls,
  local/remote retention, protection, authenticated exception review, and
  validation are implemented. Exceptions are hash-bound to the reviewed
  request artifact and final application tree. Scheduled remote sweep is
  templated; GitHub's final repository-deletion race remains a platform
  limitation.
- Phase 3: GitHub review, issue, Actions, release, and security-finding
  traceability services are implemented where authorized APIs provide data.
  GitHub rulesets are provisioned/checked; Projects, CODEOWNERS, audit-log
  export, and Azure DevOps are not implemented.
- Phase 4: operator CLI, local retry/reconciliation, historical restore,
  required-workflow drift checks, scheduled remote retention, and a persistent
  runner recovery template are implemented. Recovery is not available for
  local operations lost with ephemeral runners; complete GitHub permission
  drift reporting remains incomplete.
- Phase 5: aggregate JSON/HTML reporting, deterministic local historical search,
  and a read-only investigator prompt are implemented. Hosted Pages deployment,
  data authorization, and generative query execution remain deployment/hosting
  work, not product guarantees.
- Phase 6: aggregate Copilot usage summarization is available when authorized
  metric records are supplied; cost data is not available from that API.
  Cross-organization policy administration remains unimplemented; a local
  store can scope records by tenant but does not establish cross-org trust.
