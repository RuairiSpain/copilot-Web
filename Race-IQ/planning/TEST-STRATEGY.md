# Verification strategy

Standalone gameplay-core checks exist for the three-obstacle POC. Unity
gameplay tests and browser playthroughs remain unverified; the gates below are
the plan for further implementation evidence.

| Gate | Required checks |
| --- | --- |
| A0 compatibility | Unity-generated release web build in desktop/mobile browsers; gesture input/audio; Android export; iOS export on macOS/Xcode; package lock |
| A1 movement | Fixed-step runs at 30/60/120 rendering rates; buffer/coyote boundaries; jump release; slide clearance; wall/ledge capture; cancel/focus input |
| A2 course/obstacles | All twelve fixtures; ramps/seams; high-speed sweeps; platform carry; trampoline cooldown; rope release; collapse reset; hazard openings |
| A3 race/ghost | Start once, checkpoint order, timer includes recovery, restart reset, finish once, save failures, incompatible/corrupt replay, teleport boundaries |
| A4 slice | Human keyboard/multi-touch completion; second-race ghost; recovery from all motor states; R09 sample and timings |
| A5 distribution | Offline reload/playthrough; partial cache install and eviction; save-close-reopen; archived versions; release performance matrix |

Unit tests cover pure validation, race state/timing and replay interpolation.
Unity EditMode tests cover authoring contracts; PlayMode tests cover contacts and
input-to-motor integration. Use real browser automation for launch/focus/errors
and persistence, but do not equate automation with mobile feel or human completion.

Each obstacle gets a successful crossing, failed crossing/recovery and restart
scenario. Test nonzero initial phase, extremes within supported bounds and
combined contacts. Test standing under ceilings, rope release beside walls and
moving-platform respawn destinations.

Manual playtesting must include novice adults and age-appropriate supervised
family sessions without collecting personal information. Record anonymous timings,
failure regions and readability feedback. No assertion of child-friendly UX
from developer-only testing.

For R09 recruit at least ten novice testers, with an age-appropriate supervised
family subset before calling family UX accepted. Do not collect names or exact
ages. "First clean" means that tester's first complete zero-fall, zero-recovery,
zero-skip run after practice. Report median 60-90s and all attempts-to-clean,
first-attempt times/falls, non-completers and help requests separately. Do not
exclude non-completers without reporting them. Also record an expert reference
run to tune medals. Clean timing is not a claim about first-attempt completion.

CI later runs contract/EditMode/PlayMode checks and a licensed web build. Native
release gates need actual platform tooling/devices. Keep secret-based build jobs
away from untrusted pull-request code; never commit Unity credentials.
