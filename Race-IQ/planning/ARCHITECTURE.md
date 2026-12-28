# Architecture

## Provisional stack

Unity 6.3 LTS, C#, editor-compatible URP, Input System and Cinemachine 3.1.
WebGL2 is the baseline. Blender source assets export to Unity-compatible models;
one humanoid rig shares animations. ScriptableObjects hold authoring defaults;
versioned JSON is the portable course/replay boundary.

Exact versions and native/web export feasibility are gate A0, not established
implementation facts. Do not create fake Assets/Packages/ProjectSettings files
before an installed editor can generate and validate them.

## Proposed modules

| Module | Owns | Does not own |
| --- | --- | --- |
| Core | Typed course, replay, tuning and race-state contracts | Unity rendering, network calls |
| Simulation | Fixed-step character motor, contacts, obstacle clocks and checkpoints | Camera, UI, file writes |
| Presentation | Animation, skins, camera, audio and particles | Race authority |
| Input | Keyboard/touch/gamepad to action intents | Physics |
| Race | Start/finish, categories, timer, ordered progress and recording | Online trust decisions |
| Persistence | Local best/replay validation, atomic save and migration | Accounts |
| Authoring | Prefab placement, export and conservative validation | Public publishing |
| Online, future | Upload protocol, validation and non-colliding competitors | Required offline startup |

Use Unity Physics for queries and obstacle bodies, with a constrained kinematic
character motor. Presentation reads simulation state; it never drives collision
through animated bones. Kinematic moving obstacles are sampled from race-relative
fixed-step time. Randomness is seeded per race, not wall-clock dependent.

One motor owns position. Platforms provide contact displacement/velocity;
rope traversal is an explicit motor state with a kinematic pendulum initially,
not a joint attached to a second physics controller.

## Proposed course contract

`schemaVersion`, `courseId`, `courseVersion`, `physicsVersion`, `seed`, `theme`,
`start`, `finish`, ordered `checkpoints`, `medalTimes`, `obstacles`, optional
`collectibles` and `routes`. Each obstacle has a unique ID, kind, transform,
typed behaviour parameters, skin and sound IDs. Reject unknown major schemas,
non-finite numbers, out-of-bounds coordinates and invalid references.

Collision behaviour/impact strength must be typed and constrained. Arbitrary
script names or executable expressions are not course data. Motion cycles and
initial phase use documented units. Editor and runtime use the same validator.

## Runtime data flow

```mermaid
flowchart LR
  Input[Input adapters] --> Intent[Action intents]
  Course[Validated course and tuning] --> Sim[Fixed-step simulation]
  Intent --> Sim
  Sim --> Race[Race lifecycle and progress]
  Sim --> View[Animation camera audio]
  Race --> Record[Snapshot recorder]
  Record --> Local[Validated local storage]
  Local --> Ghost[Visual ghost sampler]
  Ghost --> View
  Local -. future opt-in .-> Online[Online validation service]
```

## Race state machine

```mermaid
stateDiagram-v2
  [*] --> Ready
  Ready --> Racing: first consumed movement or jump intent
  Racing --> Recovering: water or recovery request
  Recovering --> Racing: safe respawn
  Racing --> Finished: ordered checkpoints and finish
  Ready --> Paused: pause or focus lost
  Finished --> Paused: pause or focus lost
  Racing --> Paused: pause or focus lost
  Recovering --> Paused: pause or focus lost
  Paused --> Racing: resume prior Racing state
  Paused --> Recovering: resume prior Recovering state
  Paused --> Ready: resume prior Ready state
  Paused --> Finished: resume prior Finished state
  Finished --> Ready: retry
  Racing --> Ready: restart
  Recovering --> Ready: restart
```

Store the prior state when pausing. Pause freezes simulation and elapsed race time
in offline play; no catch-up after tab suspension. Future daily/live competition
needs a separate pause policy, not reuse of offline timing.

## Reliability and offline distribution

Bundle gameplay assets; no CDN fetches in a cached solo session. Offline web play
requires an initial successful download and versioned service-worker caching,
not an impossible first visit without network. Activate updates between races.
Never mix old course assets with new physics/replay versions.

Save failures must be visible ("Best could not be saved"), without crashing play
or pretending a record persisted. Reject corrupt/incompatible ghosts with an
explanation and allow racing without them.

### Cache and storage contract

Use an immutable `race-iq-build-<hash>` cache per release. Precache the shell,
loader, framework, WASM, data, course and required audio/art as one complete set.
Install fails if any required response is missing; keep the prior active build.
Serve correct MIME/content-encoding headers for compressed Unity files and
validate actual hosting headers in A0. Cache URLs and asset hashes are generated
from that build, not guessed filenames.

Do not auto-claim existing clients mid-race. Offer update/reload in Ready or after
finish; activate only a complete release. Retain the prior cache while clients
use it. Offline support is conditional on successful initial caching and storage
not being evicted; display cache readiness and a clear unavailable-offline error.
Test plain Safari tabs and Home Screen installation separately; neither grants
an unconditional permanence promise.

Local records/replays use an IndexedDB storage adapter with transactional writes.
Do not assume Unity file writes are durable without browser persistence flushing.
Confirm commit acknowledgement before "saved"; test close-tab/reopen/read.
Quota denial leaves the result visible but unsaved. On version update label old
records archived/incompatible and offer deletion; do not silently lose them.
Test partial install, cache eviction and old/new asset mixing attempts.
