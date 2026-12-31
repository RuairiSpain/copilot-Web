# Test cleanup campaign design review

## Reviewers

| Reviewer | Status |
| --- | --- |
| egm-design-critic | completed |
| egm-codebase-fit | completed |
| egm-implementation-readiness | completed |
| egm-clarity-reviewer | completed |
| egm-zoom-out | completed |
| egm-security-reviewer | completed |

## Findings

### Major

1. **Discovery and packet boundaries** — The base revision, exhaustive
   inventory method and exact per-PR change lists are not defined; the
   campaign-wide change list is insufficient for implementation packet
   planning. Raised by design critic, codebase fit, implementation readiness,
   clarity and zoom-out.
2. **Ledger and reconciliation** — The ledger lacks a concrete schema,
   revision identity, state transitions and reconciliation after merges,
   retries or reverts. Raised by design critic, zoom-out and security.
3. **Test-line budget** — Exact line-count calculation, rename/binary handling
   and exception approval are unclear. Raised by design critic and
   implementation readiness.
4. **Verification thresholds** — Mutation practicality, repeat counts for
   repaired flakes and executable acceptance evidence are underspecified.
   Raised by implementation readiness, clarity, zoom-out and security.
5. **Risk and completeness** — Explicit compatibility, performance,
   fixture/data-migration and rollout mitigations are missing, as is a
   criterion for proving test infrastructure has no consumers. Raised by
   design critic, codebase fit and clarity.
6. **Ownership** — Open questions do not assign owners or decision points.
   Raised by design critic, implementation readiness, clarity and security.

### Nits

- Identify affected maintainers and CI stakeholders in the problem statement
  and document the expected absence of production data migration. Raised by
  clarity and implementation readiness.

## Rejected findings

- A separate user request to create and merge PRs is not needed: the current
  user explicitly requested to “Validate and land narrow PRs”. All actual
  repository review, check, approval and merge rules still apply. Raised by
  codebase fit.

## Second review round

All six reviewers completed the second round. The following major findings
remain:

1. **Discovery completeness and ownership** — Specify repository/default
   branch resolution, subsystem partitioning and a reproducible way to find
   non-conventional tests. Classify unresolved paths as blocked.
2. **Ledger topology and schema** — Specify a canonical entry template, where
   the ledger lives across PRs and how merge, conflict and revert updates are
   reconciled without losing evidence.
3. **Packet boundaries** — Restrict the immediate authorised packet to
   discovery and require an exact reviewed file list for each later packet.
4. **Measurement and verification** — Pin the precise PR base SHA used for
   line accounting, and define the process and environment for repetitions
   and affected checks.

The second-round codebase-fit reviewer also observed that this review file
already exists, so the design's change list must call it a modification.

The user accepted the discovery-only packet boundary, default-branch ledger
topology, and pinned accounting/repetition procedures. The design was updated
accordingly. No third review round was run.
