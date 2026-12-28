# HVE Audit IQ roadmap

The phases are ordered by dependency. P0 capabilities are delivered in the
foundation and governance phases; P1 capabilities follow; P2 integrations are
optional and must not be required for core governance.

## Current implementation status

The package now contains working local policy, collection, archive, validation,
recovery, retention, traceability, restoration, and JSON reporting components.
This is a library/CLI implementation, not a production-ready hosted governance
control plane. Instant GitHub App/webhook onboarding, protected reusable merge
checks, authenticated exception approvals, scheduled remote retention,
multi-organization administration, a web dashboard, and a generative
investigation agent remain unimplemented. See the project README and
`.copilot-tracking/hve-audit/implementation.md` for operational limitations.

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
- Onboard existing and newly created repositories.
- Sanitize and incrementally archive HVE artifacts without duplicating
  unchanged content.
- Enforce required evidence and source identity at merge.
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
- Retry and reconcile incomplete archival operations; detect policy and
  permission drift.
- Acceptance: CLI contract, failure-injection, idempotency, and recovery tests
  show visible errors and no evidence loss.

## Phase 5 — Intelligence

- Restore historical HVE context and optionally preserve evidence from
  abandoned or rejected development.
- Add organization-wide governance dashboards and a read-only audit
  investigation agent.
- Acceptance: access-control, provenance, redaction, and retention tests;
  metrics do not score individual developers; investigation output distinguishes
  evidence from inference.

## Phase 6 — Optional P2 integrations

- Integrate available Copilot usage information and extend governance across
  organizations or business units.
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
