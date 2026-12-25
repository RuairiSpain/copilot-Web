# Character and animation

Original runner: oversized rounded head, compact body, large shoes/hands,
expressive face and saturated clothing. One shared humanoid skeleton, consistent
bone naming and proportions within validated retargeting limits.

## Initial states

Implement idle, walk/run blend, jump, fall, land, slide/crouch, wall jump, ledge
grab/pull-up, rope grab/swing/release, stumble/knockback, respawn and celebration.
Procedural leg/arm motion can unblock a greybox, but is not evidence of a polished
fully animated slice. Animation cannot modify the authoritative collider.

## Full planned state set

Idle, walk, run, sprint, jump, long jump, fall, land, hard landing, slide, crouch,
wall jump, ledge grab, pull-up, rope grab, rope swing, rope release, ladder climb,
balance, stumble, knockback, ragdoll, respawn and celebration.

Sprint/long jump are speed-dependent poses rather than additional mandatory
buttons. Ladder/balance/ragdoll and cosmetics are later work.

```mermaid
stateDiagram-v2
  [*] --> Grounded
  Grounded --> Airborne: jump or leave support
  Airborne --> Grounded: safe landing
  Grounded --> Sliding: slide held
  Sliding --> Grounded: released and clearance
  Sliding --> Airborne: jump or support lost
  Airborne --> Rope: eligible automatic capture
  Rope --> Airborne: jump release
  Airborne --> Ledge: eligible top capture
  Ledge --> Grounded: jump pull-up with clearance
  Ledge --> Airborne: slide to drop
  Airborne --> Airborne: wall jump
  Grounded --> Recovering: water or stuck recovery
  Airborne --> Recovering: water or stuck recovery
  Sliding --> Recovering: water or stuck recovery
  Rope --> Recovering: recovery requested
  Ledge --> Recovering: recovery requested
  Recovering --> Grounded: safe checkpoint
  Grounded --> Celebrating: accepted finish
```

Hit reactions layer on motor state and are interruptible by recovery.
The transition table in PHYSICS.md is authoritative; this diagram is a summary.
Ghosts store animation state, facing and optional blend parameters; renderers
must tolerate missing cosmetic details without moving the replay trajectory.
