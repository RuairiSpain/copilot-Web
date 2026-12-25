# Race IQ

An original, colourful, family-friendly 2.5D obstacle racer, designed for browser,
Android and iOS. Three actions: move, jump and slide. No copied characters,
branding, assets, music or course layouts.

**Status: planning package and unverified Unity POC source, not a playable
game.** No Unity project, browser build, mobile build or performance measurements
exist yet. The pure gameplay core has standalone .NET checks; Unity-specific
behaviour has not been tested. This directory is independent of the host
Copilot Web application.

See [Unity POC source and laptop setup](UnitySource/README.md) for the small
three-obstacle prototype and its explicit verification limitations.

The [document map](planning/README.md) routes future Copilot and HVE sessions
to the relevant requirements, design, architecture, backlog, source and test
evidence. [SDLC guidance](planning/SDLC.md) describes the adopted HVE Core
workflow, snapshot identity, setup and validation limitations.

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
