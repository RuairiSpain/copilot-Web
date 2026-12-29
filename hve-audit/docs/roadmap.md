# HVE Audit IQ roadmap

The phases are ordered by dependency. P0 capabilities are delivered in the
foundation and governance phases; P1 capabilities follow; P2 integrations are
optional and must not be required for core governance.

## Current implementation status

The package contains local policy, collection, archival, freshness validation,
authenticated exception approvals, ruleset provisioning, scheduled retention,
recovery, traceability, restoration, JSON reporting, and a static HTML
dashboard. Workflow and scheduled operation templates are included, but they
are not ready for enforcement: approval timing, merge queues, and credential
deployment remain unresolved. The local index can import evidence from
explicitly selected remote archives, but those archives do not preserve all
reporting records or authenticate their own manifests. This is not a hosted
governance control plane: GitHub App/webhook
installation and relay hosting, production ruleset deployment, static-site
publishing/access control, and persistent-runner setup remain customer
operations. GitHub Projects, audit-log export, Azure DevOps, and central
multi-organization administration remain unimplemented. See the README and
`.copilot-tracking/hve-audit/implementation.md` for deployment boundaries.

## Phase 0 — Project foundation and contracts

- Establish standalone Python packaging, CLI, test/lint/type-check setup, docs,
  and GitHub Actions CI.
- Add Pydantic models and YAML policy loading after reviewing the selected
  dependency versions.
- Define versioned policy and evidence schemas, profile resolution and
  inheritance, source/evidence identity, permissions, and CLI boundaries.
- Acceptance: clean install and CLI help; schema validation and deterministic
  policy-resolution tests; CI runs focused tests, lint, and type checks.

## Phase 1 — Foundation

- Provision and secure a separate audit repository for each application.
- Onboard existing repositories and accept repository-created dispatch events.
- Sanitize and incrementally archive HVE artifacts without duplicating
  unchanged content.
- Enforce required evidence and source identity through a centrally pinned,
  ruleset-required reusable workflow.
- Acceptance: mocked GitHub API integration tests cover idempotent provisioning,
  incremental snapshots, failure handling, least privilege, and merge blocking
  for missing or stale evidence.

## Phase 2 — Governance

- Implement Minimal, Standard, and Critical profiles; controlled policy
  inheritance and repository overrides; path- and risk-based profile selection.
- Validate evidence freshness and alignment with the final code, including
  reviewed commit/tree identity and tracking-cleanup exclusion.
- Add retention preview, pruning, protection, and explicitly approved
  exceptions.
- Bind exceptions to sanitized committed request artifacts and authorized
  GitHub approvals of the exact final PR head.
- Acceptance: tests cover policy precedence, freshness, retention safety,
  exception authorization/expiry, and attempted sensitive-data transfer.

## Phase 3 — Traceability

- Link work items, requirements, plans, implementation, tests, human approvals,
  pull requests, security findings, and releases where available and licensed.
- Acceptance: records retain source/event identifiers and provenance;
  integrations disabled or unavailable are reported explicitly.

## Phase 4 — Operations and recovery

- Add administration commands for onboarding/offboarding, status, validation,
  archive, restore, reconcile, doctor, policy, retention, exceptions, and
  reports.
- Retry and reconcile incomplete local archival operations; check required
  workflow/ruleset drift. Remote retention runs from a scheduled organization
  workflow.
- Acceptance: CLI contract, failure-injection, idempotency, and recovery tests
  show visible errors and no evidence loss.

## Phase 5 — Intelligence

- Restore historical HVE context and optionally preserve evidence from
  abandoned or rejected development.
- Generate static organization-scoped dashboards and provide a read-only
  investigation prompt over authorized local evidence.
- Acceptance: access-control, provenance, redaction, and retention tests;
  metrics do not score individual developers; investigation output distinguishes
  evidence from inference.

## Phase 6 — Optional P2 integrations

- Integrate available Copilot usage information and extend governance across
  organizations or business units.
- The organization-level 28-day usage report is available through an opt-in CLI
  refresh with an administrator-trusted download hostname; static dashboard
  refresh and multi-organization aggregation remain unimplemented.
- Acceptance: integrations can be disabled without affecting core governance;
  tenant boundaries are tested and unavailable usage data is never fabricated.

## Cross-cutting safeguards

- Central, least-privilege GitHub Apps and protected reusable workflows;
  developer-controlled hooks are not merge enforcement.
- Scan evidence before archival and report source exposure risks honestly.
- Use unique snapshot identifiers, conflict-safe retries, and scheduled
  reconciliation for partial archival and metadata failures.
- Retention must respect active pull requests and protected evidence.
- The investigation agent is read-only and must not present correlation as
  proof of causation.
- Avoid individual developer performance scoring.
