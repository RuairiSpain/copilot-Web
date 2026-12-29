# HVE Audit remediation design review

## Reviewers

| Reviewer | Status |
|---|---|
| egm-design-critic | completed |
| egm-codebase-fit | completed |
| egm-implementation-readiness | completed |
| egm-clarity-reviewer | completed |
| egm-zoom-out | completed |
| egm-security-reviewer | completed |

## Blockers

1. **Implementation contracts are incomplete.** Evidence-to-PR binding and
   content, centrally authorized exceptions, reviewer and plan approvals,
   merge-group membership and identity, scanner invocation, and retry states
   are not specified well enough to implement safely. Define exact schemas,
   interfaces, trust roots, control flow, errors and race handling; explicitly
   defer any separately designed capability. Raised by implementation-readiness
   and zoom-out; also raised as major by design-critic, clarity and security.
2. **The change list is not an implementation work packet.** It explicitly
   lists broad areas and omits new files for later capabilities. Produce an
   exhaustive create/modify/delete list for the approved scope and move
   unready capabilities to follow-on designs. Raised by
   implementation-readiness; also raised as major by design-critic,
   codebase-fit, clarity and zoom-out.

## Major findings

1. **Acceptance criteria combine separate behaviors and omit precise failure
   outcomes.** Split them into independently verifiable criteria, including
   fail-closed missing evidence, nonblocking pilot, approval lifecycle and
   queue races. Raised by design-critic, implementation-readiness, clarity and
   zoom-out.
2. **Legacy migration and rollback are underspecified.** Define how to
   distinguish legacy local-only operations, how to handle mixed partitions,
   and how to verify and roll back repairs without data loss. Raised by
   implementation-readiness and security.
3. **Policy exceptions and control trust are ambiguous.** Specify whether
   centrally authorized exceptions can waive the central minimum, the
   authorization mechanism, and an authenticated artifact binding. Raised by
   clarity and security.
4. **Review and queue controls lack an end-to-end trust boundary.** Specify
   authoritative events/APIs, identifiers, changed-head behavior, status
   publication, and post-merge archival guarantees. Raised by security.

## Nits and disposition

- Corrected the artifact collection and merge-group SHA citations, and renamed
  the current-state heading. Raised by codebase-fit, implementation-readiness
  and security; the cited source ranges were checked.
- Added performance, quota and growth risks. Raised by design-critic and clarity.
- Named owners are still to be assigned; role labels are provisional. Raised by
  clarity.

The blockers remain open. No user approval or independent implementation
verification has occurred.
