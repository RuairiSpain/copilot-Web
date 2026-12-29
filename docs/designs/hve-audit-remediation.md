# HVE Audit remediation

## Status

In review — user approval pending. This is a staged remediation plan,
not an implementation-ready specification for the later product features.
Do not enable enforcement based on this document alone.

Subsequent implementation has begun at the user's request without approving
this design. In particular, remote evidence can now be imported into a local
index and the replacement organization usage report can be fetched on an
opt-in basis. Neither change establishes signed evidence, complete historical
reporting, or readiness for merge enforcement. The detailed implementation
and limitations are documented in `hve-audit/README.md`.

## Problem

HVE Audit can accept stale or empty evidence and allows a repository policy
to select a weaker profile than the organization default. Its required workflow
also couples evidence validation to approval timing and mishandles merge groups.
These defects affect organizations relying on its gate or audit trail.

Claude's review identified additional security, recovery, reporting, and
traceability concerns. The assessment below distinguishes code inspection from
claims that still need a reproduction; it does not assert that a live GitHub
organization was tested.

## Goals

- Establish a safe, non-enforcing pilot and an explicit enforcement exit gate.
- Require meaningful evidence attributable to the PR and enforce a centrally
  controlled minimum policy.
- Make approval, merge-queue, archival, secret handling, and recovery behavior
  safe and observable.
- Provide a sequenced disposition for every recommendation, with regression
  tests and ownership of unresolved decisions.

## Non-goals

- Activating rulesets, creating GitHub Apps, deleting repositories, installing
  HVE Core, or processing real customer evidence during planning.
- Claiming that provenance proves AI use, that a secret scanner finds every
  secret, or that a hash alone prevents tampering.
- Azure DevOps, multi-organization governance, and additional dashboard views.

## Current state

This assessment records the baseline before the initial remediation changes.
The working tree now includes partial fixes for evidence freshness, profile
selection, HVE classification, partition routing, offline failure state, and
scheduled retention. The remaining gaps and review blockers still apply.

| Recommendation | Assessment and evidence |
|---|---|
| Old or empty evidence can pass | **Supported by inspection.** `create_snapshot` collects all configured tracking files, not just PR changes (`hve-audit/src/hve_audit/archive.py:112`); validation counts kinds and checks object integrity, but not meaningful content or PR association (`hve-audit/src/hve_audit/validation.py:252`). A changed file or task ID alone would still not prove relevance. |
| HVE files misclassified | **Supported for the named examples by the classifier.** It checks filename stem tokens in order, not paths or HVE suffixes (`hve-audit/src/hve_audit/storage.py:998`); `plan` precedes `review`. Confirm actual supported HVE versions and fixtures before specifying a complete mapping. Check ignored and untracked evidence separately: hosted CI only receives committed or explicitly supplied files. |
| Repository policy weakens profile | **Confirmed by code and an existing test.** The default allows `profile` and `rules` overrides (`hve-audit/policies/default.yaml:2`); rule selection can choose a profile below the organization default (`hve-audit/src/hve_audit/policy.py:283`). The weaker profile is currently expected by `hve-audit/tests/test_governance.py:77`, so changing it is an intentional compatibility change. |
| Approval does not rerun required workflow | **Supported.** The template has only `pull_request` and `merge_group` events (`hve-audit/templates/merge-guard.yml:3`), while the README promises review-event reruns (`hve-audit/README.md:27`). GitHub documents that required workflows ignore event filters and use default activity types; approval is not among those triggers ([GitHub documentation](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/troubleshooting-rules#supported-ruleset-workflow-events)). Replacing application approval checks with rulesets also changes authorized-reviewer and critical-plan semantics unless explicitly preserved. |
| Merge queues fail | **Supported by inspection.** Test and review jobs use only `pull_request.head.sha`, and concurrency is keyed only by PR number (`hve-audit/templates/merge-guard.yml:11`). The evidence job later changes the expected SHA to the PR head even though checkout used the merge-group SHA (`hve-audit/templates/merge-guard.yml:146`); `merge-guard` requires checkout HEAD to equal that argument (`hve-audit/src/hve_audit/cli.py:729`). Multi-PR groups require an explicit design, not just a SHA substitution. GitHub also advises against `cancel-in-progress` for ruleset workflows in its [troubleshooting guide](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/troubleshooting-rules#concurrency). |
| Secret coverage insufficient | **Supported in principle.** The best-effort patterns cover only a limited set of formats (`hve-audit/src/hve_audit/security.py:1`). The specific fake-secret examples and their handling have not been independently reproduced here. A maintained scanner is a useful layer, not a guarantee or replacement for data minimization. |
| Excessive token power and unlocked install | **Supported as a template risk, not proof of actual token permissions.** Merge guard, onboarding, recovery, and retention reference the same archive secret name (`hve-audit/templates/merge-guard.yml:115`, `hve-audit/templates/organization-onboarding.yml:28`, `hve-audit/templates/retention-sweep.yml:26`, `hve-audit/templates/recovery-reconcile.yml:28`); the actual token scopes are unknown. Templates use `pip install` without the committed lockfile. Scheduled retention applies deletion by default (`hve-audit/templates/retention-sweep.yml:28`). |
| Partition retention | **Supported.** Archive and retry reuse a registration's audit repository (`hve-audit/src/hve_audit/cli.py:668`, `hve-audit/src/hve_audit/recovery.py:201`) even when the current snapshot belongs in a new time partition. Existing mixed partitions require a separately reviewed repair plan; do not delete or silently move them. |
| Offline retry | **Supported.** Offline archival marks the operation completed even if validation fails (`hve-audit/src/hve_audit/cli.py:698`), while retry considers incomplete operations (`hve-audit/src/hve_audit/recovery.py:60`). Preserve the distinction between successful local capture and pending remote publication. |
| Quick start | **Supported.** Local onboarding calls GitHub for the offboarding topic (`hve-audit/src/hve_audit/cli.py:518`); the README calls remote storage optional (`hve-audit/README.md:153`). Offline onboarding must not silently bypass the remote offboarding guarantee. |
| Copilot usage | **Supported in code; API retirement externally corroborated.** The summary sums top-level daily values (`hve-audit/src/hve_audit/reporting.py:239`), which cannot yield distinct users over a period and omits nested counts. GitHub scheduled the legacy metrics API sunset for April 2, 2026 ([changelog](https://blog.github.com/changelog/2026-01-29-closing-down-notice-of-legacy-copilot-metrics-apis/)). No live endpoint was tested. |
| Release links | **Supported with qualification.** A release link is marked verified only when its tag resolves to the recorded PR head (`hve-audit/src/hve_audit/traceability.py:456`). Squash/merge commits commonly differ, but ancestry alone does not establish that a specific PR belongs to a release. |
| AI provenance | **Gap supported.** Snapshot fields include HVE version and general metadata, but no typed agent/model/session provenance (`hve-audit/src/hve_audit/models.py:270`). Availability and format of HVE session state remain unverified; do not assume it can be imported. |
| Central reporting | **Supported.** Dashboard and investigation query the local store (`hve-audit/src/hve_audit/cli.py:1164`); the recovery template itself requires a persistent runner (`hve-audit/templates/recovery-reconcile.yml:18`). Remote manifests cannot necessarily reconstruct locally stored reports, registrations, links, or findings. |
| Tamper evidence | **Supported as a design gap.** Content hashes are checked, but the archive repository can replace both manifest and objects (`hve-audit/src/hve_audit/archive.py:295`). Signing/attestation requires a separately trusted verifier and identity policy; it does not prevent deletion or rollback. |
| Type checking and tests | **Partially verified.** CI runs Ruff and pytest but no type checker (`.github/workflows/hve-audit-ci.yml:28`); the project has no mypy dependency (`hve-audit/pyproject.toml:15`). The claimed 58 errors, percentages, and specific line-1185 bug were not reproduced and should not be treated as established. The existing workflow test inspects YAML rather than exercising the command (`hve-audit/tests/test_enforcement.py:182`). |

## Proposed design

### Phase 0 — containment and baseline

1. Keep enforcement disabled. A pilot may use GitHub ruleset evaluation mode
   only after an administrator confirms it is non-blocking in a disposable
   organization; otherwise run locally with synthetic evidence. Do not upload
   production evidence until the secret-handling and data-access controls below
   are accepted. Correct the misleading README immediately in the implementation
   phase.
2. Record current tests, type-check diagnostics, synthetic reproductions, HVE
   snapshot identity, and supported GitHub plans/permissions. Do not use
   coverage percentages as a substitute for regression tests.

### Phase 1 — trustworthy evidence and policy

1. Resolve the organization/central profile before applying repository settings.
   The proposed minimum is the highest centrally selected profile and its
   required artifacts; repository rules can only add requirements or raise the
   profile. Reject or clearly report attempted weakening rather than silently
   granting it. Reconcile this change with legitimate administrator-owned
   exceptions and previously allowed repository overrides.
2. For PR enforcement, collect from the exact committed head and associate
   required evidence with that PR. The initial proposed rule is a nonempty,
   recognized artifact changed in the base-to-head diff; the content must meet
   explicit category-specific structural checks. An HVE task ID alone is not
   proof of association. Design an authenticated binding before supporting
   reusable or external task evidence. Report unknown formats and ignored or
   unavailable tracking files explicitly; fail closed in enforcement.
3. Use a versioned, path-and-suffix-aware classifier, with precedence for
   specific HVE files over broad tokens. Fixture mappings must be derived from
   the verified, supported HVE snapshot, including plan, plan critique,
   implementation changes, security state, and review examples. Preserve the
   old classifier only for reading historical snapshots, not for granting new
   evidence requirements. Content checks establish structure, not truth.

### Phase 2 — workflow, secrets, and operating safety

1. Separate pre-merge evidence validation from human review. Proposed default:
   GitHub ruleset enforces ordinary PR approvals and freshness; a trusted
   post-merge process re-fetches and archives final review events. Do not
   silently drop authorized-reviewer allowlists or critical plan approval:
   preserve them with an authenticated independent mechanism, or explicitly
   prohibit enforcing profiles requiring them until one is designed. Archive
   failures must surface durably and be retryable; post-merge archival is not
   itself a merge-time guarantee.
2. Design separate PR-head and merge-group identities. Tests/review must be
   bound to the exact group commit, and every included PR's evidence must be
   evaluated against authenticated PR head/base data. Do not claim support
   until multi-PR membership, SHA races, and status publication are verified
   against GitHub in a disposable organization. Remove unsafe shared
   cancellation. No fallback to a guessed first PR.
3. Add a pinned maintained scanner, proposed Gitleaks, on locally collected
   content before any object or remote upload; fail closed on findings,
   scanner failure, missing scanner, or unsupported files. Never emit matched
   values into reports/logs. Keep size/path protections and sanitization; scan
   metadata and any other upload channel too. Confirm scanner licensing,
   supported packaging, version and update process before adoption. Existing
   archives need a separately authorized exposure assessment and remediation.
4. Separate read-only policy access, evidence publication, onboarding, and
   retention deletion identities; prefer short-lived GitHub App installation
   tokens with only required repository permissions, after verifying which
   organization operations GitHub Apps actually support. Never expose a
   privileged identity to untrusted source execution. Install verified locked
   dependencies before obtaining privileged credentials. Scheduled retention
   is preview-only; deletion requires an explicitly approved protected
   environment and revalidation immediately before deletion. If such a
   deployment is unavailable, deletion remains disabled.

### Phase 3 — lifecycle reliability and reporting accuracy

1. Derive a partition from each snapshot's own creation time and policy for
   archive and retry; keep registration distinct from a single partition.
   Identify and quarantine existing mixed partitions, offer dry-run inventory,
   and require operator approval for any repair. Do not delete mixed partitions.
2. Track local capture and remote publication separately; eligible offline
   captures remain discoverable for retry, while retry re-fetches authoritative
   approvals, checks current policy and identity, and fails closed on mismatch.
   Specify migration of old completed records, including ambiguity between
   intentionally local-only and intended-to-upload operations.
3. Clarify quick start or add explicit offline onboarding with a clearly
   recorded unverified status; require online offboarding verification before
   publication. Do not pretend offline registration has checked remote state.
4. Disable misleading legacy Copilot totals, displaying unavailable rather
   than zero for missing data. Design a replacement against the current GitHub
   usage API and its retention/permission/privacy contract; never sum daily
   active users as unique users. Link releases only through authenticated,
   documented PR-to-merge-to-release relationships; distinguish unverified
   candidates and avoid inferring release membership from tag equality.
5. Add mypy to locked development dependencies and CI after reproducing and
   fixing the baseline; split `_handle` by cohesive command as needed without
   blanket ignores. Add an end-to-end merge-guard test using synthetic Git and
   verified HVE output, then run a disposable-organization pilot.

### Phase 4 — product capabilities, separately designed

- **Provenance:** define a versioned, opt-in, data-minimized schema with
  source, timestamp, and `declared` versus independently `verified` labels.
  Verify HVE session-state availability, consent and allowed fields before
  importing; no session transcripts or secrets by default. PR authorship and
  commit trailers are signals, not proof that all code was AI-generated.
- **Central index:** design an idempotent, tenant-scoped rebuild from explicitly
  authorized archive repositories with pagination, schema/hash checks,
  permissions, partial-failure reporting and no destructive replacement.
  Specify which records are actually persisted remotely and represent missing
  local-only data as unavailable.
- **Tamper evidence:** evaluate GitHub artifact attestations against the
  archive lifecycle and choose a durable signed-manifest scheme, trusted
  issuer, verification, key rotation, deletion/rollback detection, and retention.
  Do not call editable checksums a signature. These decisions need a separate
  design before implementation.

### Enforcement exit gate

An administrator may consider enforcement only after phases 1–3 relevant to
the chosen profiles pass independent security and operational review, offline
and GitHub-hosted tests, real HVE fixture checks, a disposable-organization
pilot including review dismissal and multi-PR merge queues, and a documented
rollback. Required reviewer/plan-approval semantics must be preserved. Phase 4
is a product roadmap, not a substitute for these prerequisites; whether any
phase 4 feature is mandatory for a particular organization is a governance
decision.

## Alternatives considered

- **Trust any current-tree filename or task ID:** rejected; stale, empty or
  unrelated artifacts can satisfy a gate.
- **Rerun the ruleset workflow on review events:** rejected because GitHub
  ruleset workflows do not support that trigger.
- **Enable enforcement while fixing incrementally:** rejected; known
  false-positive and false-negative gates make this unsafe.
- **Treat Gitleaks or signed manifests as complete protection:** rejected;
  scanners miss data and signatures do not prevent deletion or establish truth.

## Change list

These are proposed implementation areas, not a finalized file-level work packet;
phase-specific designs must resolve the open interfaces before coding.

- `hve-audit/src/hve_audit/archive.py`, `security.py`, `storage.py`,
  `validation.py`, `git.py`, `models.py`, and `policy.py`: evidence
  association, classification, scanner integration, metadata and policy floor.
- `hve-audit/src/hve_audit/cli.py`, `recovery.py`, `retention.py`,
  `github.py`, `traceability.py`, and `reporting.py`: lifecycle, event,
  partition, identity, release and metrics changes.
- `hve-audit/templates/merge-guard.yml`, `organization-onboarding.yml`,
  `retention-sweep.yml`, `recovery-reconcile.yml`, and a proposed separate
  trusted post-merge archival workflow: separate privileges and event handling.
- `hve-audit/tests/test_governance.py`, `test_cli.py`,
  `test_enforcement.py`, and new focused fixtures/integration tests:
  independent regressions for each acceptance criterion.
- `hve-audit/pyproject.toml`, `hve-audit/uv.lock`,
  `.github/workflows/hve-audit-ci.yml`: agreed scanner/tool dependencies,
  locked installation, type checking, and CI verification.
- `hve-audit/schemas/`, `policies/default.yaml`, `README.md`,
  `docs/requirements.md`, `docs/roadmap.md`: regenerated schemas, policy
  migration, operating requirements, limits and rollout.
- New provenance, remote index, and signing files are intentionally unspecified
  until their separate designs establish contracts and storage.

## Acceptance criteria

The named tests below are proposed and must be implemented; none was run as
part of this planning review.

1. **AC-1 — Evidence freshness:** `test_merge_guard_rejects_unchanged_or_empty_evidence`
   rejects stale, empty and whitespace-only required artifacts; committed,
   structurally valid PR evidence passes, and missing/ignored files are reported.
2. **AC-2 — Classification:** `test_hve_artifact_classification` uses verified
   HVE fixtures and checks each named plan/critique/changes/security/review
   example without cross-satisfying categories.
3. **AC-3 — Policy floor:** `test_repository_cannot_lower_central_requirements`
   covers profile, wildcard rule, stronger repo rule and centrally authorized
   exception cases; policy resolution reports attempted weakening.
4. **AC-4 — Review lifecycle:** `test_approval_lifecycle` proves approval,
   dismissal, changed head, authorized roles and critical plan semantics; a
   disposable GitHub test proves the pre-merge check does not wait on an event
   that cannot trigger it and post-merge archival records final approvals.
5. **AC-5 — Merge groups:** `test_merge_group_identity_and_membership` covers
   one and multiple PRs, concurrent groups, stale heads and missing membership;
   a disposable queue verifies results against the actual group SHA.
6. **AC-6 — Sensitive data:** `test_scanner_blocks_before_persistence` uses
   synthetic credentials of the reviewed formats, scanner failures and clean
   files; asserts no secret values reach logs, local objects or remote calls.
7. **AC-7 — Least privilege:** `test_workflow_privilege_boundaries` checks locked
   installation, separate credential roles, no privileged source execution and
   preview-only scheduled retention; an administrator validates App scopes and
   protected-environment approval in a disposable organization.
8. **AC-8 — Partitions and retry:** `test_partition_rollover_and_offline_retry`
   spans month/year boundaries, failed validation, recovery, legacy records,
   mixed-partition refusal, and idempotent retries.
9. **AC-9 — Onboarding and metrics:** `test_offline_onboarding_is_unverified`
   prevents remote publication without offboarding verification;
   `test_metrics_unavailable_not_zero` rejects invented period-wide users.
10. **AC-10 — Release traceability:** `test_release_link_provenance` covers
    squash, merge, rebase, unrelated and unresolved tags with verified versus
    candidate relationships.
11. **AC-11 — Engineering baseline:** CI runs the locked mypy configuration,
    Ruff and pytest successfully; `test_merge_guard_end_to_end` exercises the
    CLI using real-format HVE fixtures and mocked GitHub responses.
12. **AC-12 — Product designs:** separate reviewed designs specify provenance,
    index rebuild, and signed-manifest verification and their data/retention
    boundaries before those features are implemented.

## Risks and mitigations

- **Compatibility:** policy floors and freshness invalidate previously passing
  PRs; pilot in nonblocking mode, report affected repositories, publish a
  migration guide and require central approval of exceptions.
- **Confidentiality:** scanners cannot guarantee absence of secrets. Minimize
  input, keep evidence local until controls are accepted, restrict access,
  suppress match values, and define an incident process.
- **Availability:** GitHub/API/scanner outages and post-merge failures must be
  visible and retryable; never convert an unavailable control to success.
- **Performance and cost:** scanning, per-PR merge-group checks, archive
  retries, and future index rebuilds can consume runner time and GitHub API
  quota. Bound evidence sizes and concurrency, paginate results, report rate
  limits and partial failures, and measure pilot workloads before enforcement.
- **Retention and migration:** quarantine mixed partitions and retain original
  snapshots during reconciliation. Preview repairs, make them idempotent, and
  prohibit automatic deletion of ambiguous data.
- **Provenance and trust:** self-declarations can be false; external attestations
  need verified identities and cannot guarantee completeness or prevent loss.
- **Rollout/rollback:** preserve a versioned policy and workflow revision,
  baseline nonblocking results, disable the new enforcement rule if needed,
  and retain audit records and previously protected branch rules. Rollback
  must not re-enable a known-unsafe evidence gate.

## Open questions

All are blocking for the relevant implementation phase; owners are proposed.

1. **Governance owner, phase 1:** What committed or authenticated external
   evidence format binds each category to a PR, including reused plans, and
   what exact content structure is minimally acceptable?
2. **Governance owner, phase 1:** How can centrally authorized lower profiles
   or exceptions be expressed without repository-controlled weakening?
3. **GitHub administrator, phase 2:** How will named PR reviewers and critical
   plan approval be enforced without relying on unsupported review-event
   triggers? Which plans, runner and App permissions are actually available?
4. **GitHub administrator, phase 2:** What authoritative API/event contract
   enumerates every PR in a merge group, and how are changing bases handled?
5. **Security owner, phase 2:** Which scanner release, rules, deployment and
   false-positive process are approved, and which metadata paths are in scope?
6. **Operations owner, phase 3:** Which historical local-only archives should
   become retry candidates, and who authorizes repairs of mixed partitions?
7. **Product and privacy owners, phase 4:** Which AI provenance fields may be
   collected, what can be verified, and which central records must survive?
8. **Security and operations owners, phase 4:** What signing trust root,
   verification environment, rotation and rollback/deletion detection are
   required?
