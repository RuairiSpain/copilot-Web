# Coding guidelines

- Keep runtime code inside the eventual Unity project; do not couple it to the
  host Next.js app. Module dependencies follow the architecture.
- Strongly type obstacle parameters, race states and replay contracts. Validate
  JSON at boundaries and version semantic physics changes.
- No course coordinates in motor logic. Reuse obstacle components with separate
  visual prefabs and shared schema validation.
- Fixed-step simulation and rendering interpolation are separate. Never use
  rendering frame count or wall-clock time for obstacle progress.
- Input adapters emit intents. Animation reads motor state, not the other way
  around. Network dependencies are optional adapters.
- Surface import, storage and compatibility errors. No silent success-shaped
  fallback or uncontrolled remote asset loading.
- Tests target new behaviours and failure boundaries, not trivial getters.
- Keep asset provenance and requirement evidence current. Never describe planned
  states or generated builds as verified gameplay.
- Secrets belong in approved CI secret storage. Do not redistribute assets whose
  licence does not permit the intended build.
