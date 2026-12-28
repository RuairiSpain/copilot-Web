# Product requirements (proposed)

This document records the proposed product scope. It is not a claim that the
capabilities are implemented or native HVE functionality.

## Priorities

| Priority | Capabilities |
|---|---|
| P0 | Repository onboarding; configurable evidence requirements; evidence-to-code validation; sanitization; incremental snapshots; policy inheritance; retention; exceptions; archival retry and reconciliation |
| P1 | Abandoned-branch evidence; historical restoration; HVE version governance; human approvals; requirements traceability; Advanced Security linkage; release traceability; governance dashboard |
| P2 | Read-only audit investigation agent; available Copilot usage/FinOps information; multi-organization governance |

## Profiles and policy

Profile requirements are defaults to refine in versioned, administrator-owned
policy:

| Evidence | Minimal | Standard | Critical |
|---|---|---|---|
| Work item and implementation summary | Required | Required | Required |
| Research | Not required | Conditional | Required |
| Implementation plan | Not required | Required | Required |
| Architecture assessment | Not required | Conditional | Required |
| HVE review | Not required | Required | Required |
| Security assessment | Not required | Conditional | Required |
| Automated tests | Conditional | Required | Required |
| Human plan approval | Not required | Optional | Required |
| Human PR approval | Configurable | Required | Required |
| Evidence archival | Required | Required | Required |

Resolve policy from organization defaults, repository criticality, changed
paths, language/application type, work item classification, production impact,
and security/privacy requirements. Repository overrides must be explicit and
limited to settings the organization administrator permits. Do not silently
weaken inherited requirements.

## Evidence integrity and lifecycle

Each snapshot should record the source repository, final PR head SHA,
source-tree hash, plan/artifact hashes, timestamps, and changed-file
reconciliation. Reviewed-commit and test-execution SHAs are required whenever
the resolved policy requires review or test evidence; minimal-profile changes
may omit them when those evidence types are not required. Pull-request
snapshots require a base SHA so the final diff can be reconciled. Validation
must compare evidence with the actual proposed code and require a new review
after application-code changes. Tracking-file cleanup commits are excluded
from application-code comparison.

When available, record HVE execution metadata and recognized coding-agent
authorship as declared observations, not proof of AI use or review isolation.
For a verified merged PR, exclude approvals submitted after GitHub's merge time
and retain the reported merge commit and timestamp. Record the resolved audit
repository for retryable publication so recovery cannot silently change targets.
Administrators may require separately trusted signatures when rebuilding an
index; signatures authenticate the manifest and object hashes but do not prevent
rollback or establish that the evidence was truthful.
Remote validation reports are content-addressed, scanned and displayed as
unverified historical claims; they are not covered by snapshot signatures and
must not authorize enforcement or be counted as verified passing validations.

Archive only sanitized evidence, avoid duplicate content for unchanged
artifacts, and make retries/reconciliation idempotent. Retention is
administrator-defined and must protect evidence still referenced by active work.
Suggested starting values (all configurable):

| Evidence category | Suggested retention |
|---|---:|
| Merged pull requests | 365 days |
| Unmerged pull requests | 90 days |
| Abandoned branches | 30 days |
| Failed experiments | 90 days |
| Protected audit records | Administrator-defined |
| Operational cleanup logs | 365 days |

Support explicit exceptions for emergency hotfixes, automated updates,
documentation-only changes, security remediation, generated code, and legacy
migrations. Record reason, authorized approver, approval time, expiry, and any
required follow-up; an exception is evidence, not a silent bypass.

Historical restoration should label restored artifacts as historical context.
Abandoned, rejected, superseded, cancelled, and incomplete work may be retained
when policy allows.

## Human governance and traceability

Optional approval gates may assign requirements to a product owner,
architecture to an architect, plans to a technical lead, security assessments
to a security reviewer, implementation to PR reviewers, and deployment to a
release owner. Preserve the approved artifact hash, approver identity, and
timestamp through GitHub review/workflow events.

Where enabled and licensed, link GitHub Issues/Projects, Actions, Releases,
CodeQL, Dependabot, secret scanning, CODEOWNERS, repository rulesets, audit
logs, and available Copilot usage data. Azure DevOps work items are an optional
external integration. Disabled or unavailable integrations must be reported
explicitly and must not fabricate data.

## Operations, reporting, and modules

Proposed CLI areas: `init`, `onboard`, `offboard`, `status`, `provision`,
`archive`, `validate`, `restore`, `reconcile`, `doctor`; policy get/set/validate;
retention preview/prune/protect; remote index rebuilding; exception request/list; and compliance,
security, storage, and coverage reports.

The proposed modules are Provisioner, Collector, Validator, Merge Guard, Policy
Engine, Retention Manager, Recovery Manager, Audit Agent, Administration CLI,
and Dashboard.

Dashboard views may include executive coverage, engineering evidence status,
security findings, compliance approvals/retention, operations failures/policy
drift, FinOps information, and audit investigations. Candidate KPIs include
governed-repository coverage, evidence completeness, freshness after final code
changes, critical-change approval coverage, exceptions, missing records,
unresolved findings, storage growth, cleanup success, and archival failures.
Do not use these metrics as individual developer performance scores.

The investigation agent must be read-only, authorized to the repositories it
queries, and clear that historical correlations do not independently prove
causation.

## Non-negotiable safeguards

- Enforce required checks on the server; local hooks are advisory only.
- Use centrally controlled, least-privilege GitHub Apps and protected workflows.
- Scan before transfer; if the source may already have exposed a secret, report
  that fact instead of implying archival scanning reverses the exposure.
- Use unique snapshot identifiers and conflict-safe retries for concurrent
  operations; reconcile archival success followed by cleanup/metadata failure.
- Protect active evidence during pruning, and report retention or archival
  failures explicitly.
- No immutable-storage requirement, no Azure infrastructure requirement, no
  HVE Core modifications, and no historical HVE tracking files on application
  `main`.
