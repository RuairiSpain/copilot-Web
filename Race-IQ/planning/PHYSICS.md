# Physics and interaction contract

All values below are starting targets, not measurements or implementation.

| Parameter | Starting target |
| --- | --- |
| Simulation step | 1/60s |
| Coyote time | 0.120s |
| Jump input buffer | 0.150s |
| Recovery delay | 0.750s |
| Checkpoint spacing | 10-20s intended traversal |
| Run speed / jump / gravity | Choose in movement spike, then version |

Use a swept capsule/clearance motor with slope limits and fixed Z. Sliding
changes capsule height without pushing the feet through the surface. Standing
requires a clearance query. Sweeps prevent thin-obstacle tunnelling at supported
speeds; cap impulses and test fast platform/hazard interactions.

Rising jump release cuts upward velocity once for variable height. Ground/support
classification must distinguish a surface from a wall. Coyote/buffer windows use
simulation time; buffered jump consumes once on landing.

Jump context priority: rope release, ledge pull-up, eligible wall jump, grounded/
coyote jump, otherwise buffer. Ledge detection checks hands, top clearance and a
safe destination; automatic capture cannot pull through ceilings. Regrabs have a
cooldown. Recovery interrupts every traversal state.

Moving-platform displacement is applied only while supported; transfer a bounded
surface velocity on take-off. Conveyors do not move airborne players. Rope
release combines tangent velocity and bounded jump impulse. Trampolines trigger
only on descending contact, not every physics tick.

Race time is fixed-step elapsed active simulation, including recovery; rendering
interpolates independently. Process at most four simulation steps per rendered
frame. If a frame would require more than four, pause before consuming its time
and discard that suspension interval, never silently drop active simulation
ticks. Resume requires acknowledgement and clears held/buffered input. This is
the explicit offline pause policy, not a future online competition policy.

Checkpoint destinations have clear support and no hazard volume. An explicit
recover action returns to the checkpoint with the normal delay and does not
reset time. Restart R resets the whole run. Touch/controller expose both via UI.

## Race tick contract

Ready consumes the first nonzero movement or jump intent as race tick zero,
before that tick's simulation. Auto-run emits movement only after an explicit
Start gesture. Count each active simulation step, including recovery, once.
Finish is detected at the end of the first step overlapping the finish volume
with ordered checkpoints satisfied. No sub-step finish adjustment. Display
milliseconds by truncating `elapsedTicks * 1000 / 60`; compare integer ticks.
Only strictly faster valid completions replace a best. Ties keep the prior ghost.
Restart discards the unfinished recording and resets every obstacle and tick.

## Motor ownership and update order

Before each active step: latch intents; sample analytic obstacle/rope poses;
compute support displacement; apply supported carry; resolve motor sweep and
contacts; accept bounded contact impulses; process checkpoints/finish; record.
Only the motor writes player position. Query 3D collision geometry but project
accepted movement/impulses onto the fixed X/Y plane; reassert Z after resolution.
Reject authored obstacles whose collision requires leaving that plane.

The initial rope is an analytic pendulum: `angle = amplitude * sin(2*pi*t/period +
phase)`, with position and tangent velocity derived from its anchor and length.
The player does not pump the swing. Auto-capture requires configurable proximity,
relative-speed bound and clear attachment space; the spike fixes numeric bounds.
Capture stores rope ID/offset, not a dynamic joint. Release clears attachment,
consumes the jump and starts a 0.2s regrab cooldown. Recovery clears attachments,
support, external velocity and buffers; resets the cooldown on respawn.

External impulses enter the motor through one capped channel. Recovery/finish
override all movement; contact knockback detaches rope/ledge, suppresses grounded
slide and changes to Airborne. Impacts cannot stack without a configurable
cooldown. Presentation reactions never add a second impulse.

| State | Guard/action | Destination and effects |
| --- | --- | --- |
| Grounded | Jump or support lost | Airborne; consume jump or carry take-off velocity |
| Grounded | Slide held | Sliding; lower collider if clearance permits |
| Sliding | Jump or support lost | Airborne; preserve low collider until stand clearance |
| Sliding | Release with stand clearance | Grounded; restore collider |
| Airborne | Safe support contact | Grounded/Sliding according to held input |
| Airborne | Eligible wall jump | Airborne; consume jump and apply capped wall impulse |
| Airborne | Eligible rope capture | Rope; clear jump buffer and store attachment |
| Airborne | Eligible ledge capture | Ledge; clear jump buffer and hold safe anchor |
| Rope | Jump | Airborne; tangent launch, consumed jump, regrab cooldown |
| Ledge | Jump and destination clear | Grounded; pull up through validated clear path |
| Ledge | Slide | Airborne; explicit drop, capture cooldown |
| Any active traversal | Water, crush or recovery request | Recovering; clear all attachments |
| Recovering | 45 active ticks elapsed | Grounded; safe checkpoint destination |
| Any active traversal | Valid finish | Celebrating; freeze result and suppress motor intents |

No direct Rope-to-Ledge transition: release first, then capture with clearance.
Collapse removes support and thus enters Airborne; crush requests recovery.
Jump buffers cannot survive attachment, release or recovery and cause a second
jump. A1 tests every row; B07 extends the same contact contract, not another motor.
