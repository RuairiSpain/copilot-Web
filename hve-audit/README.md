# HVE Audit IQ

HVE Audit IQ is a standalone Python CLI and library for collecting sanitized
HVE evidence, validating it against Git state and policy, storing it locally,
and optionally archiving it in private GitHub repositories. It does not modify
HVE Core and does not require Azure infrastructure.

## Status and enforcement boundary

The package implements policy/schema validation, local evidence collection and
content-addressed storage, Git freshness checks, optional GitHub repository
provisioning and archival, traceability collection, local retention, recovery,
historical restoration, and aggregate reports. This repository does **not**
yet provide a protected reusable merge-guard workflow, automatic GitHub App
installation or repository-created webhook, an approval-backed exception
request flow, dashboard web application, or generative investigation agent.
The CLI can discover repositories through scheduled organization polling. The deterministic
`investigate` command searches evidence the caller already has locally; it
does not infer root cause.

The CLI is an operator tool, not a merge enforcement mechanism by itself.
Production use requires centrally controlled GitHub permissions, protected
checks/rulesets, and an independently operated deployment of the package.
Local hooks are not security controls.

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
`hve-audit onboard --organization ORG --provision`. The
`templates/organization-onboarding.yml` workflow template polls daily and
supports manual dispatch; copy it into an administrator-controlled governance
repository with the `hve-audit/` project directory. Configure the
`HVE_AUDIT_ORGANIZATION` repository variable and an organization secret named
`HVE_AUDIT_GITHUB_TOKEN` with the required repository-list/create permissions.
This is scheduled discovery, not an instantaneous repository-created webhook
or GitHub App installer. Update `policies/default.yaml` for the target
organization and populate authorized reviewer identities before enforcing
human-approval profiles.

The CLI also supports `offboard`, `status`, `restore`, `reconcile`,
`retention preview|prune|protect|remote-preview|remote-prune`, `exception list`,
`traceability sync`, `investigate`, and `doctor`. Pruning is preview-only unless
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
