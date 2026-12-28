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

**Do not enable enforcement yet.** Approval-event handling and merge queues
remain unresolved. The template explicitly fails merge-group events rather than
guessing which pull request a queue entry represents.
GitHub's [required reviewer rule](https://blog.github.com/changelog/2026-02-17-required-reviewer-rule-is-now-generally-available/)
can require approvals from designated teams, but HVE Audit does not provision
or verify a mapping from its reviewer roles to those rules. It also does not
establish that a team rule enforces approvals of specific evidence hashes.

For a manual, report-only trial on one open pull request, use a read-only GitHub
credential with access to the source repository and PR reviews. Check out the
exact PR head and make its base commit available locally, then run:

```bash
hve-audit --store /secure/hve-audit-trial merge-guard \
  --root SOURCE --repository OWNER/REPO --pull-request NUMBER \
  --base-sha BASE --head-sha HEAD --organization-policy POLICY
```

Omit `--upload`: this writes sanitized evidence and the report to the selected
local store, not to GitHub. Provide work-item, HVE version, review and test
commit inputs when required by policy, using trusted records; the command does
not run tests or reviews. A validation failure exits nonzero. An approval can
arrive after the run, so repeat the command to refresh its result. This is not
a required check or proof that enforcement is safe. Protect the local store and
its output as organizational data.

Copy `templates/merge-guard.yml` into the centrally controlled governance
repository as `.github/workflows/hve-audit-merge-guard.yml`, replacing
`ORGANIZATION/GOVERNANCE` with that repository's literal slug; do not install a
PR-editable caller workflow. The required workflow runs on pull-request updates, not review
submission/dismissal, and checks out its
own exact required-workflow SHA. It never trusts caller-supplied policy
repository, ref, test SHA, or review SHA. Configure a read-only
`HVE_AUDIT_POLICY_TOKEN` secret with access to the governance repository; it is
used only by checkout steps and is not persisted. The source-test and HVE-review
commands do not receive archive credentials. Only the final evidence/archive
job receives `HVE_AUDIT_ARCHIVE_TOKEN`, and it does not execute
source-controlled code.

After GitHub confirms a PR was merged, a trusted operator can re-run validation
and archive the final PR-head evidence with `hve-audit post-merge-archive
--root SOURCE --repository OWNER/REPO --pull-request NUMBER --base-sha BASE
--head-sha HEAD --organization-policy POLICY --upload`. Supply any required
work-item, HVE version, reviewed-commit and test-execution inputs from trusted
records. The command checks the current GitHub PR state, head and base, records
GitHub's merge commit SHA, and uploads only a passing snapshot. It requires the
appropriate private audit partition to have been provisioned. Omitting `--upload` stores
evidence locally only. The command requires the reported merge commit locally
and refuses archival if the effective policy resolved from its first parent
differs from the one resolved from the PR base. Policy documents may differ
when their resolved policies are identical. It does not independently verify
the landed tree, including for squash or rebase merges. Failed post-merge
uploads are recorded for persistent-store
recovery.
Post-merge approval collection excludes reviews submitted after GitHub's merge
time; it cannot reconstruct a historical review state that GitHub no longer
exposes.

`templates/post-merge-archive.yml` provides a separate governance-repository
workflow that verifies a merged PR via GitHub, reruns the trusted test and HVE
review commands in separate jobs, and archives the verified PR head. It accepts
manual dispatch or a `hve_audit_merged` repository dispatch; automatic use needs
an administrator-installed relay that authenticates GitHub's PR-closed webhook,
and dispatches only merged PRs. Restrict
dispatch permissions to trusted administrators and that relay.
Only a manual administrator dispatch may supply a work item; the operator must
verify it. Automated dispatch does not import a work item from the event payload,
so policies requiring one need eligible committed work-item evidence.

Configure the `hve-audit-final-source` and `hve-audit-final-archive` GitHub
environments to allow only the protected governance branch. Keep
`HVE_AUDIT_FINAL_SOURCE_TOKEN` in both environments as a source-read-only
credential and `HVE_AUDIT_FINAL_ARCHIVE_TOKEN` only in the archive environment
with source PR read and pre-provisioned audit repository write access. Do not
define these secrets at repository or organization scope. Environment
protection, App installation, relay hosting and credential scoping are
administrator responsibilities and are not configured by the template.
The workflow requires the same trusted governance scripts and variables as the
merge guard. A hosted runner loses local recovery records; retry failed runs.
Successful prerequisite jobs bind the recorded test and review SHAs; the workflow
does not archive their output. It does not rerun approval checks or make
enforcement safe.

The pinned governance revision must provide executable
`scripts/run-tests` and `scripts/hve-review` commands. They receive the
checked-out source path, repository, and event head SHA; they must fail unless
the configured repository test suite or HVE review actually completed for
that SHA. Keep their implementation and per-repository test configuration in
the protected governance repository. Missing commands fail the required check.
Fork-originated PRs do not receive repository secrets under `pull_request`;
they remain blocked unless a separately reviewed trusted App/relay deployment
is used. Do not switch to `pull_request_target`.

The `ruleset provision` CLI command is disabled until the outstanding
enforcement issues are resolved and verified. The lower-level Python
`provision_ruleset` API can still create an active ruleset and must not be used
while those issues remain. Administrators can inspect an existing ruleset with:

```bash
hve-audit doctor --github \
  --root . \
  --branch main \
  --governance-repository ORGANIZATION/GOVERNANCE \
  --governance-sha <full-commit-sha>
```

`doctor --github` reports an enforcement-readiness warning and exits nonzero
even if the configured ruleset matches.

The lower-level provisioning API is idempotent but refuses to overwrite a same-named ruleset with
different settings. Required-workflow rules are provisioned at organization
scope, scoped to the named repository and branch, and require strict status
checks plus a human approval that becomes stale on new pushes. The approval
count defaults to one and can be set from zero through six with
`--required-approvals`; use zero only when the selected governance policy does
not require human PR approval. Configure `doctor --github` to match the
existing ruleset. Provisioning requires
organization ruleset administration permission and a plan that supports
required workflows. Provision each time partition before merge-guard runs:
the archive token must be able to read PR metadata and write only to its
already-provisioned audit repositories, not create repositories. The separate
onboarding token is responsible for provisioning.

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
remote retention previews. Scheduled and manual runs are preview-only.
Deletion requires a separate, administrator-controlled procedure with approval
and an appropriately scoped deletion credential. The template does not
configure or verify environment protections; do not enable automated deletion
until an administrator has done so. The preview token needs permission to list
repositories, read audit manifests, and verify source PR status, but not delete
repositories. The CLI fails closed on inaccessible or inconsistent manifests and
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
The recovery template uses `HVE_AUDIT_RECOVERY_SOURCE_TOKEN` for checkout and
`HVE_AUDIT_RECOVERY_ARCHIVE_TOKEN` for its source-read/archive-write operations.
The retention template uses `HVE_AUDIT_RETENTION_PREVIEW_TOKEN`; keep it
read-only and separate from onboarding and archive credentials. These are
credential boundaries, not automatic guarantees of token scope or approval.

## Install

Requires Python 3.12 or newer. From this directory:

```bash
python -m pip install .
hve-audit --help
```

Archiving and remote protection updates also require a trusted `gitleaks`
executable on `PATH`. CI and the archival templates install the pinned Go
module `github.com/zricethezav/gitleaks/v8@v8.30.1`; install that version or
an administrator-approved equivalent before using those commands.

For development:

```bash
uv sync --locked --extra dev
uv run ruff check src tests
uv run mypy src
uv run pytest
```

The local evidence store defaults to `~/.local/share/hve-audit` (or
`%USERPROFILE%/.local/share/hve-audit` on Windows). Set `HVE_AUDIT_HOME` or
pass `--store PATH` before the command to select another store. The index and
evidence objects are local; remote GitHub storage is optional and requires
`GH_TOKEN` or `GITHUB_TOKEN` with suitable repository permissions. Onboarding
also requires a GitHub token to check the remote offboarding marker, even when
remote storage is not provisioned.

Local onboarding warns when sample tracking paths are ignored by Git;
`doctor` reports the same check. This is a probe, not proof that every configured
evidence path can be committed. Organization-wide onboarding does not inspect
individual repositories' ignore rules.

To recover evidence into a persistent local index from selected private audit
repositories, run:

```bash
hve-audit index rebuild --audit-repository OWNER/ARCHIVE --audit-repository OWNER/OTHER-ARCHIVE
hve-audit dashboard --tenant OWNER --output site/index.html
```

The command reads each archive at a fixed commit and verifies snapshot IDs and
object hashes. It is additive and idempotent: it does not delete local records,
and a failed run may have imported earlier snapshots. Imported repositories
without a local registration appear with unknown governance status, not as
onboarded repositories. New uploads include the available validation report as
a separate, content-addressed record. Rebuild displays these as **unverified
historical claims** in the audit report; they do not count as passing local
validation or affect enforcement. Signatures on snapshot manifests do not cover
these separate reports. Older archives may not contain them, and archives do not
include registrations, findings, or operations. Embedded exceptions are
recovered, but totals that may omit local-only records are reported as
unavailable. Matching hashes do not authenticate archives. The import uses
Gitleaks and fails rather than storing detected secrets. A snapshot first
imported from a remote archive is historical evidence and cannot authorize a
passing local validation.

Administrators may separately sign and verify a remote snapshot using OpenSSL
and an independently distributed trusted Ed25519 public key:

```bash
hve-audit attest sign SNAPSHOT_ID --audit-repository OWNER/ARCHIVE --key /secure/private.pem
hve-audit attest verify SNAPSHOT_ID --audit-repository OWNER/ARCHIVE --key /secure/public.pem
```

Keep the private key outside the repository in a directory writable only by the
signer, restrict access and protect its backup and rotation; verification keys
must be obtained through a trusted channel, not from the archive itself.
Review the snapshot and its evidence before signing; this command does not
prompt for confirmation or attest that review occurred. Signing checks the snapshot and its
objects before publication, and verification checks the fixed archive commit.
Signing is not performed automatically during archival. To require signatures
when rebuilding an index, supply `--trusted-signing-key /secure/public.pem`;
every imported snapshot must verify at the archive commit selected for that
rebuild. Without that option, import does not establish signature trust.
Signed imports remain historical and cannot authorize a passing local
validation. A valid signature attests to the exact manifest and referenced object hashes, not the truth of
the evidence before signing. It cannot prevent deletion, rollback to an older
signed version, key compromise, or archive writers withholding signatures.
There is no built-in key expiry or revocation; administrators must stop trusting
compromised or retired keys through their own key-management process.
Changing remote snapshot protection changes the signed manifest and requires a
new signature. Concurrent archive or protection updates fail on a branch
conflict rather than overwriting one another; retry the failed operation.

When configured evidence includes a committed HVE Core RPI session-state file,
snapshots extract its execution isolation and subagent agent/model/effort fields
as `hve_rpi_provenance` metadata. For pull requests, only state changed in the
PR and matching the checked-out commit is considered. Session references are
hashed for correlation, not privacy; unrelated state fields are not copied into
this metadata. These are
**declared**, self-reported observations, not proof of AI use, model identity,
isolation, or a relationship to the code. Missing metadata does not mean AI was
not used; an `incomplete` marker means parsing or size limits prevented a full
projection. Collection still archives configured evidence files themselves
after sanitization and scanning, so do not commit sensitive session contents.
For merge-guard snapshots, a GitHub Copilot coding-agent PR author or a matching
Copilot co-author trailer is also recorded as a declared observation. Trailers
are self-asserted, and a bot-authored PR alone does not establish how its code
was produced. Other agents and other trailer formats are not recognized.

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
`allowed_repo_overrides`. A repository profile or rule cannot reduce the
organization or central profile minimum. For PR snapshots, evidence only
counts when it is nonempty, changed in the PR and matches the committed head.
Markdown must contain text beyond headings and comments; JSON must be a
nonempty object or array. These checks do not establish that the content is
meaningful or accurate. HVE security-plan files are classified as security
evidence, including their review summaries; those summaries do not substitute
for code-review evidence.
Do not enable enforcement yet: approval-event handling, merge queues and
credential deployment still require remediation.

Reports accept the same policy-file options and `--root` to locate the local
repository policy. Security and Copilot usage refreshes require their respective
integration opt-ins; cached security findings remain available if refresh fails.
For the replacement Copilot organization usage API, an administrator must also
specify the exact trusted HTTPS hostname used by GitHub's signed report links:

```bash
hve-audit report finops --tenant ORG --organization-policy policy.yaml \
  --metrics-download-host REPORT-HOST
```

The token needs permission to view organization Copilot metrics. Only aggregate
28-day report data is requested; daily active users are not added together.
The distinct 28-day count is shown only when GitHub supplies it. Signed URLs and
raw reports are not persisted, redirects are rejected, and a host change requires
an updated administrator-supplied hostname. The static dashboard does not refresh
this API.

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
`HVE_AUDIT_ONBOARD_TOKEN` with the required repository-list/create permissions.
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
credential patterns are redacted. Before local snapshot persistence or remote
publication, Gitleaks scans the sanitized evidence and manifest with bundled
rules; missing or failed scans block the operation. Scanner output is discarded.
This is best-effort sanitization, not complete DLP or PII detection; review
the configured collection paths and retain separate secret-scanning controls.
If content was already committed to the source repository, archive
sanitization does not undo that exposure.

Snapshots record source and review/test commit references, hashes, timestamps,
and changed paths. Validation excludes `.copilot-tracking/` and
`.hve-tracking/` from source-tree comparisons. It cannot prove the quality or
truthfulness of human-authored evidence. GitHub integrations require customer
permissions and are reported as unavailable when data cannot be retrieved.
The legacy Copilot metrics API was retired; the replacement organization report
is opt-in and may be unavailable due to permissions, policy, host configuration,
or missing data. No cost is inferred.

GitHub Issues, Actions, releases, Code Scanning, Secret Scanning and Dependabot
are supported where enabled and authorized.
Verified release links establish that the merged PR commit is in the tagged
commit's ancestry; they do not prove that the change was not subsequently
reverted.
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
