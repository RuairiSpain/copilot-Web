# Game design

## Core loop

Choose practice or time trial, see the three controls, start by moving, cross
rhythmic obstacles, recover at checkpoints, finish, earn a medal and retry against
a personal ghost. Timer includes falls and respawn delays; no score grinding.

Use an original toy-like stadium above water. Safe platforms between obstacle
clusters allow children to pause and read the next challenge. Humour comes from
soft impacts, squash/stretch and quick recovery, never violent damage.

## Rules

- Movement accelerates to run speed; no separate sprint button.
- Jump supports 120ms coyote time, 150ms input buffer and variable height.
- Slide reduces collider height; standing requires overhead clearance.
- Ropes/ledges attach automatically only inside an eligible capture region.
  Jump releases a rope or starts a pull-up; context priority is documented.
- Wall jump uses jump beside a climbable wall; never adds a fourth required input.
- Water/out-of-bounds starts a 0.75s proposed checkpoint recovery.
- Finishing freezes the race result, not the celebration renderer.
- Medals use authored thresholds; personal-best replay replaces only a faster,
  valid, compatible completion in the same assistance category.

## Difficulty and race readability

Teach each mechanic alone, then pair it with one known mechanic. Hazards have a
visible wind-up, a safe opening and a safe recovery platform. Never punish a
player before a threat is visible. Optional shortcuts trade time risk for reward
but cannot invalidate the checkpoint order.

The slice targets 60-90s for a first clean run. Faster expert runs are allowed.
Collectibles and alternative routes are stretch content for the slice, required
later for course variety. Do not pad course time with unavoidable waiting.

## Modes and assistance

Practice allows trial and checkpoint recovery without writing competitive bests.
Time trial requires a complete start-to-finish run. Assistance can enable auto-run
and slower obstacle cycles; reduced motion is presentation-only. Assistance
settings are immutable during a run and part of the record key.

Four closed slice categories: Standard, AutoRun, Gentle and GentleAutoRun.
Gentle uses fixed 0.75x hazard cycle speed; all profiles retain identical motor
gravity/jump tuning and variable jump height. AutoRun is optional independently
of Gentle. Medals and local bests are labelled by category; Standard is the
default competitive category. Continuous/custom physics settings are future
practice-only work. Reduced motion never affects categories.

## Originality

Use reference mechanics as genre research. Invent course layouts, runner design,
world art, obstacle skins, branding and sounds. No Xbox Avatars or copied UI.
