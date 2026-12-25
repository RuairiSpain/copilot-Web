# Race IQ document map

Use this index to find existing project context for Copilot and HVE workflows.
These documents are project inputs, not evidence that an HVE workflow ran.
Read the relevant documents for the task rather than treating every future
feature as current scope. Paths below are relative to this file.

## Current starting point

The immediate three-obstacle POC has source and standalone core checks, but
has not been compiled or played in Unity. It is not a Unity project or a
playable build. [POC setup and limitations](../UnitySource/README.md) describes
its controls, scope, verification command and outstanding engine checks.
[Backlog](BACKLOG.md) distinguishes it from the larger planned slice.

## Find the right source

| Need | Canonical starting point |
| --- | --- |
| Project overview and scope | [Race IQ README](../README.md), [PRD](PRD.md) |
| Game mechanics and player experience | [Game design](GAME-DESIGN.md), [physics](PHYSICS.md), [UX design](UX-DESIGN.md) |
| Character and animations | [Character animations](CHARACTER-ANIMATIONS.md), [art direction](ART-DIRECTION.md) |
| Obstacles and courses | [Obstacle catalogue](OBSTACLE-CATALOGUE.md), [level design](LEVEL-DESIGN.md), [level editor](LEVEL-EDITOR.md) |
| Architecture and decisions | [Architecture](ARCHITECTURE.md), [decisions](DECISIONS.md), [research](RESEARCH.md) |
| Competitive research | [Competitive analysis](COMPETITIVE-ANALYSIS.md), [starter archive intake](RESEARCH.md#supplied-starter-archive-intake) |
| Delivery and evidence | [SDLC and HVE setup](SDLC.md), [roadmap](ROADMAP.md), [backlog](BACKLOG.md), [test strategy](TEST-STRATEGY.md) |
| Coding and performance | [Coding guidelines](CODING-GUIDELINES.md), [performance](PERFORMANCE.md) |
| Ghosts and future multiplayer | [Multiplayer](MULTIPLAYER.md) |
| Reference material | [Gameplay references](../references/gameplay-videos.md) |
| POC source and checks | [Unity source](../UnitySource/README.md), [core checks](../tests/CoreChecks/Program.cs) |

The PRD's R01-R12 describe the larger planned vertical slice, not completed POC
acceptance. Competitive analysis is preliminary; direct source verification and
Unity/toolchain validation remain outstanding. Check the linked documents and
actual code for the latest evidence before drawing conclusions.

## HVE session handoff

Start with [project instructions](../AGENTS.md) and [SDLC guidance](SDLC.md),
then invoke the appropriate available HVE skill for the requested work. Supply
the relevant document paths and requirement IDs to the workflow; avoid copying
specifications into multiple tracking files.

HVE workflow artefacts belong under the repository-root `.copilot-tracking/`.
Review artefacts before committing them; committed files are available to
future checkouts and hosted sessions on branches containing those commits.
Keep reviewed project decisions and acceptance evidence in versioned project
documents or an approved phase PR, and do not commit sensitive transcripts,
credentials or personal data. If expected tracking artefacts are missing,
report the gap rather than inventing a completed phase or review.
