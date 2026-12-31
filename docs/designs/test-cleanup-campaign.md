# Test cleanup campaign

## Status

Approved for the discovery phase on 2026-12-31 by @RuairiSpain.

## Problem

The monorepo contains independently maintained test suites and CI lanes. A
test's existence alone does not establish that it still protects a distinct
behaviour. Maintainers and CI users bear the maintenance and execution costs.
Cleanup must be based on production contracts and retained
regression evidence, not line count. The repository prohibits deleting or
weakening tests to make a run pass (`AGENTS.md:33-38`).

## Goals

- Inspect every tracked test-owning subsystem, or record a specific blocker.
- Remove demonstrated obsolete or redundant coverage and unused test
  infrastructure without removing independent behaviour, safety, platform,
  or integration coverage.
- Repair valuable flaky tests when their cause and retained behaviour can be
  verified.
- Maintain a durable ledger and land small independently reviewable PRs.

## Non-goals

- Changing product behaviour, disabling checks, changing CI selection, or
  producing a release.
- Chasing a deletion percentage or replacing tests solely to preserve counts.
- Silently modifying the repository's exact HVE snapshot.

## Current state

- The root web application exposes typecheck, lint, Vitest, and Playwright
  commands (`package.json:10-18`); CI runs them alongside a PostgreSQL service
  (`.github/workflows/ci.yml:12-29`, `:46-69`).
- Root permission handlers reject timed-out bridge requests and separately
  guard destructive shell invocations (`src/server/permission-modes.ts:61-93`,
  `:122-139`); tests exercise these boundaries
  (`tests/permission-modes.test.ts:18-56`, `:86-97`).
- Event logging assigns session sequence numbers transactionally
  (`src/server/event-log.ts:11-26`); its integration tests use a real database
  and exercise concurrent appends (`tests/event-log.test.ts:6-15`, `:36-50`).
  They are not interchangeable with mocked unit tests.
- Foundry Doctor requires its own instructions, phase verification and
  independent reviews (`foundry-doctor/AGENTS.md:11-29`). Race IQ distinguishes
  unverified Unity source from a validated project
  (`Race-IQ/AGENTS.md:3-8`).
- The repository requires an exact HVE snapshot (`AGENTS.md:73-80`); treat
  its tracked copy as a blocked external snapshot rather than editing its
  tests in place without an approved upstream/snapshot update process.
- The prior CI-tuning changes in the current worktree are unrelated. The user
  selected a separate clean worktree for this campaign.

## Proposed design

1. In a separate clean worktree, query the GitHub repository default branch
   using `gh repo view --json defaultBranchRef`, fetch that branch from
   `origin`, and record its fetched SHA and branch name before inventorying.
   If the default branch cannot be determined or fetched, block discovery.
   Enumerate tracked paths at that SHA with
   `git ls-tree -r --name-only <base_revision>`. Inspect project test-runner
   and build manifests, CI workflow and script references, conventional test
   locations, test APIs, nested instructions and project boundaries. Use
   tracked-path searches and inspect non-secret tracked text as needed; never
   read `.env` files, secrets or restricted content. Each independently
   configured project or package root is a subsystem, subdivided by module or
   package where it has separate production and test owners. Give each a
   repository-relative root and unique ID. Classify discovered test sources,
   fixtures, harnesses and runners by owner; record search commands and
   unmatched or uncertain areas as blocked, including vendored, generated
   and submodule content. Reconcile newly tracked tests against the ledger
   before each PR and at campaign close.
2. Create `.copilot-tracking/test-cleanup-ledger.md` on the campaign branch.
   Maintain one entry per subsystem with production paths read before tests,
   contracts, retained tests, proposed and completed removals, checks and
   results, mutation evidence or reason it is impractical, PR link, and
   outstanding risks/blockers. Include the campaign base SHA and, per entry,
   subsystem ID, inventory paths, production paths, contract-to-test mapping,
   disposition and reason, commands/results, mutation or blocker evidence,
   line delta, PR URL, merge/revert SHA, and next action/owner. Never record
   sensitive data or transcripts.
   The authoritative ledger is merged to the default branch through PRs.
   Process one cleanup PR at a time. Each PR contains its ledger updates for
   the work it proposes; after merging or reverting it, record its URL and
   merge or revert SHA in the next ledger update before starting another
   cleanup packet. Resolve conflicts against the latest default-branch ledger,
   retaining both histories; do not mark a merged or reverted change solely
   from local state. A final ledger-only PR records the last result.

   Use one Markdown section per subsystem with these fields:
   `ID`, `root`, `status`, `owner`, `inventory and discovery commands`,
   `production paths`, `contracts and retained tests`, `packet paths`,
   `changes and evidence`, `checks`, `line delta`, `PR and merge/revert SHA`,
   and `risks and next action`. Each field is required; write `none` or
   `not yet` when applicable. The header records the remote, branch and base
   SHA.

   States are `not started`, `in progress`, `checked`, and `blocked`; a
   subsystem is checked only after all its inventoried areas have been
   evaluated, including areas where no safe deletion was identified. Start
   work by changing `not started` to `in progress`; mark `blocked` with an
   owner and concrete cause when proof cannot be completed. Before retrying,
   reconcile each entry with the PR and merge state. A reverted PR reopens its
   affected entries and records the revert SHA and a next action.
3. Before editing each subsystem, read its governing instructions and
   production paths; identify observable contracts and plausible faults.
   Then inspect its tests and fixtures. Retain distinct integration, platform,
   security, concurrency, error-handling and regression boundaries.
   Consolidate only when the retained test would detect the same relevant
   fault in the same applicable environment. Remove fixtures or mocks only
   after confirming all consumers.
4. Discovery and ledger maintenance are the only initial implementation
   packet; this design alone does not authorise any cleanup edit. Before each
   cleanup packet, record its exact production, test, fixture, and
   infrastructure paths and contract evidence in the ledger; review the
   resulting narrow file list as a separately reviewed packet before editing.
   Make a subsystem-scoped PR in
   a separate clean worktree. Preserve the
   unrelated original worktree. Apply a no-net-growth budget to the physical
   lines of changed test sources and text fixtures combined, measured against
   the exact PR base SHA recorded when its branch is created. If the target
   branch advances, update the recorded base and recalculate before merge.
   Use `git diff --no-renames --numstat <base-sha> HEAD`
   and sum added minus deleted lines for the ledger-classified test sources
   and text fixtures, treating renames as delete-plus-add. List binary
   fixtures separately by path and before/after size. Record the calculation
   in the PR and ledger; a positive delta requires an explicit justification
   and PR approval. Do not remove independent contracts to offset necessary
   growth.
5. Run each affected check, plus the full relevant suite whenever safe
   selection is uncertain. Preserve existing required checks and follow the
   project's CI, review, branch-protection and merge rules. Do not merge on
   failing or missing required checks; record environmental blockers. For each
   removed or consolidated check, where practical introduce a reversible fault
   in an isolated worktree and demonstrate that a retained test fails for the
   intended reason, then discard the fault. Mutation is impractical when the
   required environment is unavailable, the fault cannot be isolated safely,
   or the target cannot be changed without affecting unrelated tests; record
   the exact cause and retain the original protection when equivalence remains
   uncertain. For repaired flakes, record a reproducible diagnosis and run
   the repaired test 20 times as separate fresh processes in the affected
   environment, then run its normal affected suite. Record the exact commands,
   runtime, platform and environment setup for both checks per PR.
6. Merge each PR only after its required checks and reviews actually pass.
   Update the ledger with the merged revision and move to the next area;
   blocked areas remain open with a concrete cause and next action. Do not
   bypass human approvals, branch protection, required reviews or checks.

## Alternatives considered

- Bulk-delete tests that look alike: rejected because similar assertions can
  cover different failure modes or execution environments.
- Apply a global deletion target: rejected because it incentivises removal of
  independent contracts and does not prove reduced cost or better signal.

## Change list

- `docs/designs/test-cleanup-campaign.md`: this campaign design.
- `docs/designs/test-cleanup-campaign.review.md`: create the independent
  design review.
- `.copilot-tracking/test-cleanup-ledger.md`: durable campaign inventory,
  contract evidence, PR progress and blockers.
- No cleanup files are authorised in the initial packet. Each subsequent
  separately reviewed ledger packet must list exact test, fixture and
  infrastructure paths before its implementation.

## Acceptance criteria

- AC-1: Compare `git ls-tree -r --name-only <base_revision>` and the documented
  runner/configuration/CI and test-API searches against the ledger: every
  identified test-owning path is assigned, and every uncertain path is
  blocked with a concrete cause. Each subsystem is `checked` or `blocked`.
- AC-2: Every removal or consolidation has a retained contract and test
  recorded, with targeted mutation evidence or a specific impracticability
  reason. Independent security, platform and integration checks remain.
- AC-3: Every PR records the test-line delta, justification for positive
  growth, approval of any exception, executed affected checks and their actual
  results. Recompute the delta with the numstat procedure above. No PR is
  merged with required checks or approvals missing.
- AC-4: Every addressed flaky test has its cause, repair and repeated
  verification recorded; verify 20 isolated invocations and the normal suite.
  Unresolved flakes remain explicit blockers or risks.
- AC-5: The original unrelated worktree changes are not included in campaign
  PRs, and no release is created.
- AC-6: Before removing a fixture or harness, inspect its tracked consumers and
  runner configuration and record the search and results; affected project
  commands must pass.

## Risks and mitigations

- Incorrect equivalence can remove unique protection: contract mapping,
  independent boundaries and fault injection are required before deletion.
- Large or unavailable integration environments may block proof: retain the
  tests, report the exact missing capability and do not claim completion.
- An unavailable required check or review prevents merging; do not override it.
- Test-line accounting may obscure distinct coverage: justify growth rather
  than remove independent coverage.
- Preserve runner and platform compatibility. Compare affected-suite execution
  time when a candidate claims a performance improvement; do not claim a
  reduction without comparable measurements.
- No production data migration is planned. For database fixture or test
  infrastructure changes, verify setup, isolation and cleanup on the affected
  supported environment; block changes that require an unapproved migration.
- Roll out one independently reviewed PR at a time; reconcile the ledger
  against the merged or reverted revision before continuing that subsystem.
- Revert an individual merged PR if it weakens coverage or causes instability;
  leave the ledger evidence intact.

## Open questions

- Repository maintainer @RuairiSpain: decide an upstream or snapshot-update
  route for HVE tests before that area can be checked; do not alter the snapshot
  in place.
- No cleanup candidate is preselected. The discovery-phase coordinator is
  responsible for recording exact candidates and fault-injection evidence in
  each subsystem entry before requesting separate approval of its cleanup
  packet.

## Review decisions

- The user accepted an initial discovery-and-ledger packet and exact per-PR
  file lists, rather than speculative campaign-wide deletion lists.
- The user accepted revision-aware ledger reconciliation, explicit physical
  test-line accounting and justification/approval for positive PR deltas.
- The user accepted documented fault-injection blockers, 20 isolated
  repetitions for repaired flakes, consumer checks before fixture removal,
  explicit compatibility risks, and named blocker owners.
- After the second review the user accepted discovery-only authorisation,
  sequential default-branch ledger updates with merge/revert reconciliation,
  pinned per-PR base SHAs and fresh-process repetition evidence.
