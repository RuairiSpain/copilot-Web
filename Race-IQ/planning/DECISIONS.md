# Decisions and review

## D01: Scope the first handoff to planning

The supplied process says to plan and independently challenge the architecture
before implementation. This directory is a specification handoff, not a browser
prototype. Existing repository applications remain unchanged.

## D02: Provisional Unity 6.3 LTS

Choose Unity for C#, animation/editor tooling and native mobile alongside web.
The version is provisional until A0 establishes exact patch/package compatibility
and representative device performance. Godot requires a GDScript web path;
Babylon.js remains a browser-first fallback with native/tooling tradeoffs.

## D03: Offline-first, visual ghosts before networking

Solo simulation and local persistence have no backend dependency. Snapshot ghosts
are visual records, not authoritative competitive validation. Live opponents
will be non-colliding.

## D04: Use existing editor tooling first

Prefab/scene authoring plus typed JSON export/validation is enough for one course.
Custom runtime editing/publication is a later milestone.

## D05: Prefer explicit traversal states

A single motor owns movement. Rope pendulum traversal, ledge capture and platform
carrying do not introduce a competing ragdoll/joint controller into the slice.
Always-available checkpoint recovery bounds softlocks.

## Independent contrarian review

An independent contrarian agent read the planning package and reviewed complexity,
performance, UX and feasibility. It found no blocker to starting the compatibility
spike, but identified material contracts to resolve before controller/replay work.
The following resolutions were incorporated; this is design review, not
implementation acceptance or a second review of the revisions.

| Finding | Resolution |
| --- | --- |
| Replay timestamps, fields and limits unclear | MULTIPLAYER defines 60Hz integer ticks, 20Hz plus forced samples, teleport stepping, bounded encoding and storage |
| Start/finish, ties and restart ambiguous | PHYSICS defines consumed-intent start, end-step finish, integer comparison, tie retention and discard on restart |
| Motor transitions and impulse ownership incomplete | PHYSICS transition table owns movement, attachment, knockback, recovery and clearance; animation diagram is explicitly a summary |
| Rope/contact update order ambiguous | Analytic non-pumped pendulum, fixed-plane projection and obstacle-before-motor update contract |
| 60-90s population/clean-run definition missing | PRD/TEST-STRATEGY define ten novice testers, first zero-fall completion after practice, with failures/non-completers reported |
| Offline cache and durable saves incomplete | ARCHITECTURE defines complete hash caches, atomic install, controlled update, eviction/error UX and transactional save-close-reopen checks |
| Assistance combinations unbounded | Four closed profiles with 0.75x Gentle preset; labelled records/medals and no custom ranked settings |
| Auto-run and touch response unspecified | Explicit Start, directional override, 48-unit targets, three-pointer checks and separate simulation/physical latency measurement |
| Performance budgets/catch-up not enforceable | A0 explicitly tests/revises budgets; over-four-step hitches pause visibly instead of silently dropping ticks |
| Recovery/checkpoint and status inconsistencies | 45-tick default within 0.5-1s range; start plus five checkpoints; review status recorded here |
| Backlog dependencies and optimistic schedule | B07 depends on moving-contact packet; replay contract provisional until B09; rebase estimates after A0/A1 |

Minimum devices and exact motor speeds/impulse/capture limits remain intentional
spike outputs, not verified constants. The reviewer suggested dropped catch-up
time with record invalidation; this was not adopted. Offline explicitly paused
time is already permitted, so automatic acknowledged suspension is consistent
and avoids silently divergent clocks. Future online rules are separate.
