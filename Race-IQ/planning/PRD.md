# Product requirements

## Vision and boundaries

Race IQ is an original, playful obstacle time-trial game for children and adults.
Stylised 3D rendering supports movement constrained to X/Y; Z is environmental
depth. Landscape keyboard, touch and controller input share three actions.
Single-player must run without accounts or backend availability.

This handoff covers specifications and feasibility review. Implementation starts
with a compatibility spike, then the vertical slice. Native applications, twenty
courses, monetisation and public services are not deliverables of this handoff.

## Initial milestone requirements

| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| R01 | One original outdoor stadium and animated cartoon runner | Browser playthrough and asset provenance |
| R02 | Run, variable jump and slide with fixed movement plane | Controller tests and keyboard/touch playthroughs |
| R03 | Twelve configurable obstacle types | Per-type fixtures and complete integrated playthrough |
| R04 | Water failure, safe checkpoints and 0.5-1s recovery | Falls at every checkpoint; race clock continues |
| R05 | Race timer, progress, finish and personal records | Race lifecycle tests and persistence across reload |
| R06 | Personal-best visual ghost | Snapshot interpolation tests and second-race observation |
| R07 | Smooth automatic side camera | Ascents, large obstacles, respawn and finish review |
| R08 | Offline single-player after installation/cache population | Disconnect network, reload and finish a race |
| R09 | 60-90s intended first clean completion | First zero-fall completion median from at least 10 novice testers; practice allowed, attempts/failures also reported |
| R10 | No permanent traps | Adversarial playthrough plus always-available recovery |
| R11 | Performance measured against explicit budgets | Device, build, browser and percentile report |
| R12 | Documentation accurately states implementation status | Requirement-to-evidence table at each gate |

Minimum obstacle set: fixed platforms, gaps, ramps, swinging hammers, vertical
pistons, rotating sweepers, trampolines, conveyor belts, moving platforms,
collapsing floors, swinging ropes and climbing walls.

## Release priorities

P0 beyond the slice: practice, time trial, personal ghosts and validated medal
benchmark ghosts. The slice requires medal times but not benchmark playback.
P1: friend ghosts, up to three asynchronous opponents, daily challenges and
leaderboards. P2: non-colliding live head-to-head, four-player racing, invitations
and matchmaking. P3: championships, tournaments and community course creation.

No pay-to-win, paid random loot, forced failure advertising, unrestricted public
chat or unnecessary children's data collection. Future monetisation is outside
the prototype.

## Definition of done

All R01-R12 require recorded evidence, not generated files or unchecked claims.
Mobile browser compatibility and native mobile acceptance are distinct.
Any unmet criterion remains outstanding; reductions require an explicit decision.
