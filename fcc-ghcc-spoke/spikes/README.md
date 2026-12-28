# Phase 0 spikes

One script per **Verify** item in the PRD. Each creates short-lived objects named `spike-<name>-<run id>`, records every request and response to `findings/<spike>.json` (token never recorded), prints a one-line verdict, and deletes what it created.

**Run these only against a throwaway enterprise**, with a classic token that has `manage_billing:enterprise` (the property spike also needs organization admin rights). `SPIKE_CONFIRM_THROWAWAY=yes` is required to run against `api.github.com`; it is separate from the assignment-fixture confirmation.

## Running

```sh
export GITHUB_TOKEN=...            # classic token, throwaway enterprise
export GITHUB_ENTERPRISE=my-test-enterprise
export SPIKE_CONFIRM_THROWAWAY=yes # needed only for api.github.com
export SPIKE_CONFIRM_UNASSIGNED=yes

SPIKE_TEAM=platform                      node spikes/teams-as-resources.js
SPIKE_ORG=my-org SPIKE_REPO=my-repo      node spikes/property-to-assignment.js
SPIKE_USER=some-login                    node spikes/budget-overlap.js
SPIKE_CONFIRM_UNASSIGNED=yes SPIKE_ORG=my-org SPIKE_USER=some-login node spikes/org-as-resource.js
SPIKE_CONFIRM_UNASSIGNED=yes SPIKE_ORG=my-org SPIKE_REPO=my-repo   node spikes/org-vs-repo-precedence.js
```

SPIKE_CONFIRM_UNASSIGNED=yes SPIKE_USER=some-login node spikes/user-state-response.js

The other spikes follow the same pattern; each file's header comment lists its inputs and what its verdicts mean.

To rehearse against the mock instead, start `npm run mock` and set `GITHUB_API_BASE=http://127.0.0.1:4010`, `GITHUB_TOKEN=test-token`. Assignment confirmation is still required: a localhost endpoint may be a proxy. The mock's answers are guesses, so a rehearsal checks the script, not GitHub.

## Assignment and retention safety

All assignment probes—including `teams-as-resources`, `property-to-assignment`, `user-state-response`, `org-as-resource`, `org-vs-repo-precedence`, and `budget-overlap`—require `SPIKE_CONFIRM_UNASSIGNED=yes` before mutation, regardless of API destination. Set it only after an operator has prepared dedicated unassigned throwaway fixtures for the target team/org/user/repository; `budget-overlap` also requires the target user to be unassigned before creating a usage-blocking budget. These scripts do not inspect or independently verify current assignments, and concurrent changes can still race with the operator's check. Missing confirmation stops the run before the first API write. The `SPIKE_CONFIRM_THROWAWAY=yes` guard is a separate safeguard allowing calls to `api.github.com`; it does not replace the assignment-fixture confirmation. The mock-backed test helper explicitly supplies `SPIKE_CONFIRM_UNASSIGNED=yes` for its fresh isolated fixture.

`budget-overlap`, `org-as-resource`, and `org-vs-repo-precedence` delete created objects by default. `SPIKE_KEEP=yes` retains the test cost centers/budgets only after the required assignments and complete three-way budget setup are verified; otherwise cleanup runs even in keep mode. Findings list retained IDs. Use the retained org/repo assignments for their manual billing-attribution check, then delete them afterwards. Existing budgets are not intentionally deleted. If an individual budget deletion fails, the spike records the failure and continues attempting the remaining deletions.

## Status

| Spike | Script | Gates | Inputs |
| --- | --- | --- | --- |
| teams-as-resources | written | Phase 2 | `SPIKE_TEAM`, `SPIKE_CONFIRM_UNASSIGNED=yes` |
| property-to-assignment | written | Phase 5 | `SPIKE_ORG`, `SPIKE_REPO`, `SPIKE_CONFIRM_UNASSIGNED=yes`, optional `SPIKE_POLL_SECONDS` |
| budget-overlap | written, precedence needs a manual step | Phase 3 | `SPIKE_USER`, `SPIKE_CONFIRM_UNASSIGNED=yes`, optional `SPIKE_KEEP=yes` |
| org-as-resource | written, billing attribution needs a manual step | Phase 2 | `SPIKE_ORG`, `SPIKE_USER`, `SPIKE_CONFIRM_UNASSIGNED=yes`, optional `SPIKE_KEEP=yes` |
| org-vs-repo-precedence | written, billing attribution needs a manual step | Phase 5 | `SPIKE_ORG`, `SPIKE_REPO`, `SPIKE_CONFIRM_UNASSIGNED=yes`, optional `SPIKE_KEEP=yes` |
| override-expiry-field | written | Phase 4 | `SPIKE_USER` |
| user-state-response | written | Phase 4 | `SPIKE_USER`, `SPIKE_CONFIRM_UNASSIGNED=yes` |
| azure-subscription-api | written | Phase 2 | optional `SPIKE_AZURE_SUBSCRIPTION` (without it a rejection is inconclusive) |
| rate-limits | written, read-only | Phase 3 | optional `SPIKE_RATE_CALLS` |
| audit-log-actor | written; also rerun after a UI edit | Phase 3 | optional `SPIKE_AUDIT_ONLY`, `SPIKE_AUDIT_TARGET`, `SPIKE_AUDIT_ACTION`, `SPIKE_AUDIT_WAIT_SECONDS`, `SPIKE_AUDIT_INTERVAL_MS`, `SPIKE_AUDIT_LOOKBACK_SECONDS` |
| github-app-auth | written | Risk mitigation | `SPIKE_APP_TOKEN` (an installation token you minted) |

## Reading a finding

Each file has `verdict` (`accepted`, `rejected` or `inconclusive`), a plain-language `summary`, `details` with the facts the spike was after, and `steps` with every request and response. Commit findings after checking that no real user names or emails need removing; the mock server and `lib/endpoints.js` are corrected from them.

The budget spike cannot decide which overlapping budget wins, because that needs real usage. Run it with `SPIKE_CONFIRM_UNASSIGNED=yes SPIKE_KEEP=yes`, follow the manual step only if the finding reports a complete verified setup and retained IDs, then delete the budgets and cost center by hand. The org assignment spikes likewise require `SPIKE_KEEP=yes` for their manual usage check; otherwise their temporary assignments are cleaned up.
