# Level editor

## Incremental tooling

The slice uses Unity's existing scene/prefab inspector with typed obstacle data,
grid snapping, safe checkpoint markers, validation and JSON export/import.
No bespoke runtime editor is needed for the first course.

Next internal-tool increment: placement palette, move/rotate/scale handles,
modular platform construction, side/top views, pan/zoom/orbit, obstacle tuning,
start/finish/checkpoints/collectibles/routes, immediate playtest and undo/redo.
Use Unity Undo for editor authoring rather than building a second history engine.

Player-facing runtime editing, course sharing, moderation and publication arrive
only after offline courses and stable schemas. Runtime undo/redo uses commands;
imports do not load scripts or arbitrary remote assets.

## Validation

Require exactly one start/finish, unique IDs, ordered safe checkpoints, finite
transforms, supported kinds, sane bounds and resource budgets. Static reachability
uses a conservative jump envelope based on actual motor tuning and clear landing
areas. It is not proof that a dynamic rope/hammer combination is solvable.

Check periodic hazards for candidate crossing windows; flag uncertain dynamic
combinations for playthrough rather than reporting false success. Check trapped
regions and ensure checkpoint recovery is always accessible.

Publishing complex courses requires a successful full playthrough on the same
course and physics versions, plus moderation when sharing becomes public.
Changing geometry/tuning invalidates that evidence. Public submission limits and
rate controls are future server work, not enforced by local JSON validation.
