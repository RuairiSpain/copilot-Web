# Obstacle catalogue

Every component separates collision/motion from a themed visual prefab.
Shared data: ID, position, rotation, positive scale, speed, movement pattern,
cycle seconds, initial phase in radians, collision mode, impact strength, skin
and sound IDs. Kind-specific schemas reject unsupported combinations.

| Slice component | Behaviour and player interaction | Configuration and acceptance |
| --- | --- | --- |
| Fixed platform | Supports running, landing and sliding | Bounds, material; stable contacts at edges |
| Gap | Authored absence of support above water; jump across | Width and landing region; reachable with configured jump envelope |
| Ramp | Continuous slope, climb/run/jump | Slope and length; no seam snagging or unintended launch |
| Swinging hammer | Periodic pendulum strike; wait, jump or slide past | Pivot, length, angle, period, phase, impulse; readable safe opening |
| Vertical piston | Extend, dwell, retract; pass while retracted | Stroke, cycle fractions, phase; no crushing trap |
| Rotating sweeper | Rotating soft bar in the gameplay plane | Radius, height, angular speed; slide/jump opening and bounded knockback |
| Trampoline | Launch on downward contact, with cooldown | Launch velocity, capture width; no repeated-contact acceleration |
| Conveyor | Adds surface velocity while grounded | Belt velocity; no conveyor force in midair |
| Moving platform | Carries rider using contact displacement | Path, period, phase; stable ride, jump momentum and return opportunity |
| Collapsing floor | Warn, collapse after contact, reset | Delay, absent duration; resets on race restart and supports recovery |
| Swinging rope | Auto-capture, pendulum motion, jump release | Anchor, length, arc, capture region, cooldown; no regrab loop or inaccessible release |
| Climbing wall | Eligible wall jumps and automatic top ledge catch | Bounds, jump impulse, ledge region; repeated jumps with safe top exit |

Impacts produce capped knockback and brief stumble/airborne animation. If motion
cannot recover, explicit checkpoint recovery remains available. Reset every
component from race time/seed on restart; do not leak collapsed/occupied state.

## Expansion library

| Family | Planned kinds | Required interaction principle |
| --- | --- | --- |
| Traversal | Stairs, beams, low ceilings, ladders, nets | Move/jump/slide; automatic attach and balance |
| Mechanical | Punching blocks, pendulums, wheels, elevators, sliding platforms, seesaws, tilting platforms | Clear periodic openings and stable contact motion |
| Momentum | Bounce pads, ice, speed ramps, fans, chains, zip lines, spring launchers | Bounded velocity, visible direction, safe release |
| Environmental | Falling platforms, balloons, boulders, jets, electrical barriers, tentacles, doors, falling objects | Telegraph before collision and guaranteed escape/recovery |
| Creative | Rubber ducks, inflatable gloves, jelly, bubbles, cannons, carts, doughnuts, curved rails | Reuse underlying behaviours where possible |

These are planned, not implemented. Prefer a visual skin over a new behaviour
when it provides no new player decision. Never let visual water imply a safe
surface when it is a failure volume.
