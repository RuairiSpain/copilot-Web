# Race IQ

An original, colourful, family-friendly 2.5D obstacle racer, designed for browser,
Android and iOS. Three actions: move, jump and slide. No copied characters,
branding, assets, music or course layouts.

**Status: reviewed planning package, not a playable game.** No engine project,
browser build, mobile build, gameplay tests or performance measurements exist
yet. This directory is independent of the host Copilot Web application.

Start with [PRD](planning/PRD.md), [game design](planning/GAME-DESIGN.md),
[research](planning/RESEARCH.md), [architecture](planning/ARCHITECTURE.md) and
[backlog](planning/BACKLOG.md). [Decisions](planning/DECISIONS.md) records the
engine recommendation and independent review resolutions.

The first implementation gate is a tiny Unity web/mobile compatibility spike,
not twenty levels. The vertical slice then grows incrementally to one original
60-90-second stadium course with twelve obstacle types and a personal-best ghost.
Future editors and online modes must not delay offline play.

## Implementation handoff

1. Confirm licensing eligibility and access to Unity, Android tooling and macOS
   with Xcode for iOS. Pin the editor patch and compatible packages in the spike.
2. Follow backlog dependencies, adding evidence after each gate. Do not mark a
   browser build accepted until it has been played in actual browsers.
3. Keep specifications and asset provenance aligned with implementation.
   Record measured performance separately from proposed budgets.

Reference [image galleries and videos](references/gameplay-videos.md) are for
analysis only. No reference media has been downloaded or licensed for reuse.
