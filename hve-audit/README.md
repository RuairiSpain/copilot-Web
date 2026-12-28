# HVE Audit IQ

HVE Audit IQ is a standalone Python CLI and library for collecting sanitized
HVE evidence, validating it against Git state and policy, storing it locally,
and optionally archiving it in private GitHub repositories. It does not modify
HVE Core and does not require Azure infrastructure.

## Status and enforcement boundary

The package implements policy/schema validation, local evidence collection and
content-addressed storage, Git freshness checks, GitHub repository provisioning
and archival, traceability collection, local and scheduled remote retention,
recovery, historical restoration, aggregate reports, and a static HTML
dashboard. Centrally controlled merge-guard and recovery/retention workflow
templates are provided. A read-only investigator prompt uses deterministic
local search and does not infer root cause.

Production enforcement requires centrally controlled GitHub permissions, a
pinned required workflow, a required workflow ruleset, and an installed GitHub
App or equivalent credentials. Local hooks are not security controls.

## Protected merge enforcement

Copy `templates/merge-guard.yml` into the centrally controlled governance
repository as `.github/workflows/hve-audit-merge-guard.yml`, replacing
`ORGANIZATION/GOVERNANCE` with that repository's literal slug; do not install a
PR-editable caller workflow. The required workflow is event-driven, reruns on
review submission/dismissal, cancels stale concurrent runs, and checks out its
own exact required-workflow SHA. It never trusts caller-supplied policy
repository, ref, test SHA, or review SHA. Configure a read-only
`HVE_AUDIT_POLICY_TOKEN` secret with access to the governance repository; it is
used only by checkout steps and is not persisted. The source-test and HVE-review
commands do not receive archive credentials. Only the final evidence/archive
job receives `HVE_AUDIT_GITHUB_TOKEN`, and it does not execute
source-controlled code.

The pinned governance revision must provide executable
`scripts/run-tests` and `scripts/hve-review` commands. They receive the
checked-out source path, repository, and event head SHA; they must fail unless
the configured repository test suite or HVE review actually completed for
that SHA. Keep their implementation and per-repository test configuration in
the protected governance repository. Missing commands fail the required check.
Fork-originated PRs do not receive repository secrets under `pull_request`;
they remain blocked unless a separately reviewed trusted App/relay deployment
is used. Do not switch to `pull_request_target`.

An administrator can provision and verify the active ruleset:

```bash
hve-audit ruleset provision \
  --repository ORGANIZATION/APP \
  --branch main \
  --governance-repository ORGANIZATION/GOVERNANCE \
  --governance-sha <full-commit-sha>

hve-audit doctor --github \
  --root . \
  --branch main \
  --governance-repository ORGANIZATION/GOVERNANCE \
  --governance-sha <full-commit-sha>
```

Provisioning is idempotent but refuses to overwrite a same-named ruleset with
different settings. Required-workflow rules are provisioned at organization
scope, scoped to the named repository and branch, and require strict status
checks plus a human approval that becomes stale on new pushes. The approval
count defaults to one and can be set from zero through six with
`--required-approvals`; use zero only when the selected governance policy does
not require human PR approval. Configure the same value for `ruleset provision`
and `doctor --github`. Provisioning requires
organization ruleset administration permission and a plan that supports
required workflows. A separate write-capable
`HVE_AUDIT_GITHUB_TOKEN` is required for audit-repository creation and archive
publication; it must not be replaced with a source-repository-only token.

## Exceptions, onboarding, and scheduled operations

An exception request must be committed as exactly one of
`.copilot-tracking/exception-request.json` or
`.hve-tracking/exception-request.json`. Artifact path globs do not control
discovery of these canonical files. Its JSON fields include `repository`,
`pull_request_number`, `exception_type`, `reason`, `expires_at`,
`follow_up_required`, and `follow_up_due`. The request
is sanitized and content-hash bound to an authorized GitHub approval of the
request's commit and the same application source tree at the final PR head.
This permits a tracking-only cleanup commit to remove the request before merge
without retaining HVE tracking files in application `main`. Configure
`exception_approvers` and `exception_max_days` in
administrator-owned policy; repository policy cannot change approver identity.
Editing the request changes the reviewed hash, and a request inherited
unchanged from the PR base cannot waive evidence. Comment-only reviews do not
replace approvals; dismissals and changes-requested events revoke them. A
request alone never waives missing evidence.

Offboarding writes the durable `hve-audit-offboarded` topic to the source
repository before updating local registration state. Onboarding, merge
validation, and organization discovery check this marker, so ephemeral runner
SQLite state is not the authority for offboarding. Removing the topic is an
administrator-controlled re-onboarding action. The token must have permission
to read and update repository topics.
Use `hve-audit onboard --re-onboard` only after verifying the remote topic
has been removed. Re-onboarding is explicit and cannot occur merely because
the topic lookup succeeds with no marker.

`templates/organization-onboarding.yml` accepts `repository_dispatch` events
of type `repository_created` as well as daily discovery. GitHub Actions cannot
subscribe directly to an organization webhook: an administrator-installed
GitHub App or equivalent webhook relay must verify the `repository`/`created`
event and dispatch the owner/name payload to the governance repository. The
relay/App installation and its secrets are external deployment prerequisites;
polling remains the fallback.

Install `templates/retention-sweep.yml` in the governance repository to run
remote retention. Scheduled runs apply policy; manual runs preview unless
`apply` is selected. The token needs permission to list repositories, read
audit manifests, verify source PR status, and delete eligible private
time-partition repositories. The command fails closed on inaccessible or inconsistent manifests and
revalidates the partition immediately before deletion. A verified private
partition with no `snapshots/` directory is reported as an empty skip, not as a
retention failure. Closed pull requests require an explicit boolean merge
status; non-`unmerged` categories retain their own configured duration.
The sweep currently evaluates all partitions with the supplied organization
policy; it does not reconstruct per-repository policy overrides from archived
snapshots. Use a policy that is at least as protective as every governed
repository until repository-specific policy resolution is implemented.

`templates/recovery-reconcile.yml` is for an explicitly persistent
self-hosted runner and must use the same durable `HVE_AUDIT_HOME` as the local
operations it reconciles. GitHub-hosted runners are ephemeral and cannot
recover another job's local SQLite state. Remote archive publication uses a
single Git commit and can be retried by rerunning the failed merge-guard
workflow, which is idempotent. Recovery fetches and verifies each pending PR's
recorded head, refreshes authoritative review states, and validates against
that snapshot commit rather than a fixed `main` checkout. Do not interpret the
self-hosted template as a hosted control plane.

## Install

Requires Python 3.12 or newer. From this directory:

```bash
python -m pip install .
hve-audit --help
```

For development:

```bash
uv sync --locked --extra dev
uv run ruff check src tests
uv run pytest
```

The local evidence store defaults to `~/.local/share/hve-audit` (or
`%USERPROFILE%/.local/share/hve-audit` on Windows). Set `HVE_AUDIT_HOME` or
pass `--store PATH` before the command to select another store. The index and
evidence objects are local; remote GitHub storage is optional and requires
`GH_TOKEN` or `GITHUB_TOKEN` with suitable repository permissions.

## Quick start

```bash
hve-audit init --file .hve-audit.yaml --profile standard
hve-audit policy validate --file .hve-audit.yaml
hve-audit onboard --root .
hve-audit archive --root . --base-sha <base-commit> --pull-request 123
hve-audit validate --root . --snapshot-id <snapshot-id>
hve-audit report compliance --tenant <github-owner>
```

`archive --upload` provisions/verifies a private, time-partitioned repository
and uploads the snapshot only when validation passes. GitHub credentials are
never written into the archive. Policy sources can be layered with
`--organization-policy`, `--central-policy`, and `--repository-policy`;
repository overrides are restricted by the organization policy's
`allowed_repo_overrides`.

Reports accept the same policy-file options and `--root` to locate the local
repository policy. Security and Copilot usage refreshes require their respective
integration opt-ins; cached security findings remain available if refresh fails.

Before using a profile that requires human approval, configure the authorized
reviewer identities in the organization-owned policy. For Critical, configure
the plan-approval roles as well:

```yaml
hve_audit:
  profile: standard
  approval_roles:
    pr_reviewer:
      - release-reviewer
```

Approval identities are matched against GitHub review events and the recorded
final source/artifact hashes. An empty reviewer allowlist intentionally fails
closed rather than treating an arbitrary stored approval as authorization.
For an offline local archive that later receives approval, run
`traceability sync <snapshot-id>` followed by
`reconcile --retry-remote`; recovery creates a distinct snapshot containing
those authenticated approval events before uploading it.

Organization onboarding can be run on demand with
`hve-audit onboard --organization ORG --provision`. Copy
`templates/organization-onboarding.yml` into an administrator-controlled
governance repository with the `hve-audit/` project directory. Configure the
`HVE_AUDIT_ORGANIZATION` repository variable and an organization secret named
`HVE_AUDIT_GITHUB_TOKEN` with the required repository-list/create permissions.
This is scheduled discovery, not an instantaneous repository-created webhook
or GitHub App installer. Update `policies/default.yaml` for the target
organization and populate authorized reviewer identities before enforcing
human-approval profiles. Repository-created events require an external App or
webhook relay to issue the documented `repository_dispatch`; no public webhook
receiver is bundled.

The CLI also supports `offboard`, `status`, `restore`, `reconcile`,
`retention preview|prune|protect|remote-preview|remote-prune|sweep`,
`exception list`, `traceability sync`, `investigate`, `dashboard`,
`ruleset provision`, and `doctor`. Pruning is preview-only unless
`--apply` is specified. Remote pruning also requires
`--confirm-repository owner/name` and only deletes wholly expired, verified
private time partitions, revalidating manifest protection and open pull-request
state immediately before deletion. Local retention protects PR-linked
snapshots unless `--verify-pr-status` fetches current GitHub PR state. To make
protection effective for remote pruning, use
`retention protect SNAPSHOT_ID --audit-repository owner/name`; the command
persists the mutable protection flag in the remote manifest and local index.
Restored artifacts are written beneath a
`historical-context/<snapshot-id>/` directory and include a warning marker.

Generate a self-contained aggregate dashboard with
`hve-audit dashboard --tenant ORG --output site/index.html`. It reads the
caller's local authorized store; publishing to GitHub Pages and controlling
viewer access are deployment responsibilities. The `hve-audit-investigator`
prompt in `.github/agents/` only searches evidence available in that local
store. It is not an authorization boundary and must only be used where
organizational data-handling policy permits that model flow.

## Evidence safety and limitations

Collection rejects symlinks, binary or invalid UTF-8 files, sensitive
filenames, oversized inputs, and recognized high-entropy credentials. Known
credential patterns are redacted. This is best-effort sanitization, not
complete DLP or PII detection; review the configured collection paths and
retain a separate secret-scanning control. If content was already committed
to the source repository, archive sanitization does not undo that exposure.

Snapshots record source and review/test commit references, hashes, timestamps,
and changed paths. Validation excludes `.copilot-tracking/` and
`.hve-tracking/` from source-tree comparisons. It cannot prove the quality or
truthfulness of human-authored evidence. GitHub integrations require customer
permissions and are reported as unavailable when data cannot be retrieved.
Copilot usage APIs do not expose spend, and no cost is inferred.

GitHub Issues, Actions, releases, Code Scanning, Secret Scanning, Dependabot,
and aggregate Copilot usage are supported where enabled and authorized.
GitHub Projects, GitHub audit-log export, Azure DevOps work items, and a
centrally hosted multi-organization control plane are not implemented.

Local SQLite metadata currently has no schema migration command. Back up the
store before upgrading across incompatible schema changes. GitHub branch
history is not immutable; remote deletion requires explicit confirmation and
private-repository checks, but repository deletion is still destructive.

## Project layout

```text
hve-audit/
├── docs/                 # Requirements and phased roadmap
├── policies/             # Starter organization defaults
├── schemas/              # Generated policy and evidence JSON Schemas
├── scripts/              # Schema generation
├── src/hve_audit/        # Python package and CLI
├── templates/            # Administrator-installed workflow templates
├── tests/                # Unit and CLI tests
└── pyproject.toml        # Package metadata and tooling configuration
```

See [docs/requirements.md](docs/requirements.md) and
[docs/roadmap.md](docs/roadmap.md) for product scope, acceptance criteria,
limitations, and remaining work. Implementation risks and decisions are
tracked in the monorepo's `.copilot-tracking/hve-audit/implementation.md`.
