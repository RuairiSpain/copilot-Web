# Ghosts and multiplayer

## Offline personal-best replay

Record course ID/version, physics version, schema version, seed, assistance
settings, timestamped movement intents, snapshots, character rotation/facing,
animation states, checkpoint timestamps and finish time. Keep input history for
diagnostics; replay visual snapshots, never assume cross-platform determinism.

Proposed sampling: 20Hz snapshots, fixed-step input changes. Interpolate between
neighbouring timestamps; step across discontinuities such as respawn/teleport
instead of drawing a ghost flying back through the course. Clamp at replay ends.
Ghost has no collider and cannot activate obstacles/checkpoints.

### Replay contract for A3

Use `replaySchemaVersion` independently of `courseSchemaVersion`. All times are
integer ticks at 60Hz relative to tick zero of the race. A ghost samples exactly
the current race tick plus presentation interpolation; pausing freezes both.
Snapshots occur every third tick and additionally at checkpoints, recovery
entry, teleport and finish. Deduplicate same-tick samples; the final authoritative
pose is retained. Never interpolate beyond the finish tick.

| Field | Encoding contract |
| --- | --- |
| Tick | Unsigned integer, nondecreasing; unique per snapshot |
| Position | Three signed millimetre coordinates inside validated course bounds |
| Rotation | Quantised yaw in hundredths of degrees; motor remains on fixed Z |
| Animation | Known state ID, facing sign and quantised blend value |
| Discontinuity | Boolean on teleport destination; step instead of interpolate |
| Input changes | Tick, signed quantised movement, jump edge/held and slide held |
| Events | Checkpoint ID/tick, recovery entry/teleport tick, finish tick |

Race recording limit is 600s; longer practice may continue without recording.
Maximum 36,001 input-change rows, 16,000 snapshots and 2MB encoded replay.
Cap event rows at 2,000; terminate recording visibly on overflow without ending
play or pretending a replay was saved. Include forced tick-zero and finish
snapshots. Snapshots need no velocity for linear visual interpolation.
Budget includes metadata, inputs and events, not just position samples.

Bound retained local records/replays to 16MB across courses and versions.
Replacing a best is atomic; on quota pressure offer deletion of older replays
rather than silently evicting the current best. Old-version records can be shown
as archived but cannot race against changed physics/course versions.

Key records by course version, physics version and assistance settings. Validate
monotonic finite times, bounded positions, snapshot counts, known states, ordered
checkpoints and finish consistency. Store a best only on complete valid finish;
a local record is still not authoritative or cheat-proof.

Use one bounded record per key initially, with visible storage failure and
user-controlled deletion. No names, accounts or device identifiers are required.

## P1 asynchronous services

Friend challenges and up to three opponents reuse visual ghosts. Daily races fix
course version, seed, physics version and category. Signed server metadata,
submission limits and validated progress precede public leaderboards.

Snapshots establish visual playback, not authoritative results. Server-side
verification needs controlled simulation/version policy and plausibility checks;
input replay alone cannot prove honesty when physics differs across platforms.
Unverified uploads must never be presented as validated competitive times.

## P2 live races

Authoritative starts/results and shared obstacle time; non-colliding competitors;
client prediction for the local runner, interpolation for opponents; bounded
latency reconciliation, reconnect window, explicit disconnect/DNF handling,
version rejection and rate-limited protocols. Offline solo never waits for these.

Prototype validation before choosing a transport/backend. Four-player racing,
matchmaking and invitations require operational costs, abuse handling and latency
tests; they are not merely turning on a network library.
