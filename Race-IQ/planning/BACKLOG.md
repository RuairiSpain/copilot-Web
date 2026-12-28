# Engineering backlog

The separate three-obstacle POC has source and standalone core checks under
`UnitySource/` and `tests/CoreChecks/`; Unity import, scene generation and
browser validation remain outstanding. This does not constitute a Unity project
or acceptance of the full vertical slice below.

For the POC playthrough, use the questions in
[competitive analysis](COMPETITIVE-ANALYSIS.md) to assess control clarity,
obstacle timing and recovery. These observations inform later work; they do not
replace the Unity and browser acceptance evidence.

| ID | Work packet | Depends on | Exit evidence |
| --- | --- | --- | --- |
| B00 | Confirm licence/tooling; generate Unity 6.3 LTS project, lock compatible packages | Reviewed planning | Editor patch, manifests, build instructions |
| B01 | Representative web/mobile compatibility spike | B00 | A0 device/build/input evidence and engine go/no-go |
| B02 | Typed course/tuning/replay schemas and validator | B01 | EditMode boundary tests and version policy |
| B03 | Three-action input and constrained character motor | B02 | A1 timing/contact/input tests |
| B04 | Automatic camera and baseline original rig | B03 | Ascents/respawn/view tests; animation provenance |
| B05 | Fixed platforms, gaps, ramps, conveyor, trampoline | B03 | Per-type crossing/failure/restart fixtures |
| B06 | Hammer, piston, sweeper, moving platform, collapse | B05 | Periodic motion/contact/reset tests |
| B07 | Rope, climbing wall and ledge states | B03, B06 | Capture/release/clearance/recovery tests with shared moving-contact contract |
| B08 | Race lifecycle, safe checkpoints and local records | B02, B03 | Clock/progress/recovery/persistence tests |
| B09 | Recorder and non-colliding best ghost | B08 | A3 replay/version/storage boundary tests |
| B10 | Original 60-90s course via prefab authoring/export | B04, B06, B07, B08 | A2/A4 full crossing and human timing evidence |
| B11 | Character/audio/water/HUD/accessibility polish | B09, B10 | Original/licensed art; keyboard/touch UX review |
| B12 | Offline cache, build CI and release profiling | B11 | A5 offline/update/performance evidence |
| B13 | Acceptance audit and documentation sync | B12 | R01-R12 evidence or explicit outstanding list |

B02-B12 must include their own targeted tests; do not defer all verification to
B13. Internal editor extensions beyond export/validation, benchmark ghosts,
collectibles, alternate routes and twenty-level content follow accepted B13.

B02's replay contract is provisional until B09 exercises actual movement/events.
B03 establishes basic motor/contact and jump feel; B07 implements full wall/ledge
and rope traversal after moving contacts are proven. A1's early tests cover only
implemented basic states; B07 adds the remaining PHYSICS transition tests before
A2 acceptance. Rebase schedule estimates after B01 and B03; do not expand content
if movement/camera feel fails novice playtesting.
