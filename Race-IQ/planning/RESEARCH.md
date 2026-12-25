# Reference and engine research

Research date: 2026-12-25. Findings below use retrieved search excerpts with linked
sources. Direct page retrieval failed in this environment; videos were not
watched and linked images were not individually inspected. Treat source conflicts
and unverified historical details explicitly, not as established facts.

## Historical mechanics

| Area | Evidence | Design consequence |
| --- | --- | --- |
| Original game | [MobyGames](https://www.mobygames.com/game/49782/doritos-crash-course/): 2010 release; USA, Europe, Japan; five courses each; checkpoints, medals and unlimited retries | Short recovery, easy entry and mastery through times |
| Movement | Same source: run, sprint with balance risk, jump, duck and slide | Remove dedicated sprint input; preserve momentum and humorous impacts |
| Original hazards | Same source: moving platforms, conveyors, swings, chains, ropes, paint pellets, trampolines, temporary platforms and hammers | Timing, jumping, sliding and automatic attachment are sufficient core interactions |
| Sequel | [Xbox launch listing](https://news.xbox.com/en-us/2013/05/08/arcade-doritos-crash-course-2/): run, jump, slide, wall jump; medals, stars and unlocks | Introduce wall jumping only after the basic controller feels good |
| Replays | Same official listing: up to three asynchronous friend clips | Snapshot playback first; do not infer deterministic simulation |
| Multiplayer | [Xbox announcement](https://news.xbox.com/en-us/2013/05/13/games-crash-course-2-announcement/): up to three other players, on/offline, split-screen and asynchronous clips | Online live play is feasible but independent of initial solo work |
| Advanced traversal | [TrueAchievements walkthrough](https://www.trueachievements.com/game/Doritos-Crash-Course-2/walkthrough): slide jumps, wall jumps, split paths and stars | Use authored risk/reward routes, not paid traversal advantages |
| Service dependence | [MobyGames sequel](https://www.mobygames.com/game/72158/doritos-crash-course-2/): servers closed 15 October 2014, leaving it unplayable | Never gate offline solo play on a service |

Official Xbox posts disagree: the launch listing says four worlds, while the
later announcement describes five. Do not confidently report an exact sequel
world/course count from these excerpts. The walkthrough uses stars; MobyGames
describes coins. Currency terminology is not relevant to Race IQ and remains
unresolved. Download totals and critic scores in the supplied concept have not
been independently verified here and are not business evidence.

The attached image shows four split-screen side-view race panels with timers,
star counters and position cues, over a deep 3D water environment. It supports
the readable 2.5D camera concept, not any inference about hidden controls or
network implementation.

The user also supplied five first-game stills. Visible elements include bright
red platforms, ramps, suspended rounded obstacles and orange block structures,
with stadium/city scenery behind the racing plane. The largest still visibly
includes a silver-medal target and a stuck/skip prompt. This supports readable
benchmark UI and discoverable recovery, not inferred motion or copied geometry.
Race IQ recovery returns to a checkpoint; skipping is not a valid time trial.

## Engine comparison against official documentation

| Option | Strengths | Constraints | Decision |
| --- | --- | --- | --- |
| Unity 6 | C#, native Android/iOS, animation/prefab/editor ecosystem; Web input includes touch and gamepads | Web loading/memory, mobile GPU budgets, licence eligibility, licensed build tooling | Provisional choice |
| Godot 4 | Open-source editor, native exports, lightweight authoring workflow | Official web export docs say C# projects cannot export; web uses Compatibility/WebGL2, not Forward+/Mobile | Alternative only with GDScript and prototype evidence |
| Babylon.js | Browser-first TypeScript, 3D animation and physics integration | Native feature parity is not complete; authoring tools and wrapper integration need extra work | Fallback if browser-first spike favours it |

Official sources:

- [Unity 6 support](https://unity.com/releases/unity-6/support): 6.3 LTS support
  through December 2027; 6.0 support through October 2026. Recommend 6.3 LTS,
  not an unpinned "latest Unity 6".
- [Unity web compatibility](https://docs.unity.com/en-us/engine/6000.0/manual/platform-specific/webgl/intro/browsercompatibility):
  WebGL2, 64-bit WebAssembly browser; lists iOS Safari 15+ and Android Chrome 58+.
  These are engine compatibility floors, not Race IQ's tested support promise.
- [Unity web input](https://docs.unity.com/en-us/engine/6000.0/manual/platform-specific/webgl/develop/input):
  touch, keyboard and gamepads; browsers may require focused user interaction.
- [URP compatibility, 6000.3](https://docs.unity.com/en-us/engine/6000.3/manual/render-pipelines/universal-render-pipeline/requirements):
  use the editor-distributed pipeline version; WebGL2 baseline, not experimental
  WebGPU.
- [Cinemachine for 6000.3](https://docs.unity.com/en-us/engine/6000.3/manual/packages-list/packages-all/pack-safe/com-unity-cinemachine):
  released 3.1 versions include 3.1.8.
- [Cinemachine/Input System integration](https://docs.unity3d.com/Packages/com.unity.cinemachine@3.1/manual/InputSystemComponents.html):
  integration exists; Race IQ's camera needs no user camera actions.
- [Godot web export](https://docs.godotengine.org/en/4.8/tutorials/export/exporting_for_web.html):
  C# limitation; single-threaded export since 4.3 improves macOS/iOS compatibility.
  Recheck the installed stable release rather than treating 4.8 docs as a pin.
- [Babylon Native](https://github.com/BabylonJS/BabylonNative): targets Android/iOS
  among other platforms but explicitly warns about incomplete feature support.
- [Babylon Havok](https://doc.babylonjs.com/features/featuresDeepDive/physics/havokPlugin):
  separate WASM physics integration; SIMD requires iOS 16.4+.
- [Unity Personal eligibility](https://unity.com/products/unity-personal):
  current headline threshold is less than USD 200,000 revenue/funding in the
  last twelve months. Some indexed text is stale; check applicable terms and
  organisational eligibility before adopting or budgeting.

No package has been installed or compatibility-tested. Pin the exact 6000.3 patch,
URP, Input System and Cinemachine through the Package Manager and lockfile during
the spike; the Input System version remains unverified. Never invent a tested
manifest from documentation excerpts.

## Feasibility and effort

This is a feasible original successor, not a quick asset reskin. The hardest
work is movement feel, rope/platform interactions, expressive animation, mobile
browser performance and level iteration. Twenty levels multiply QA/content work
even when components are reused.

For one experienced full-time developer with suitable original/licensed assets:
a basic movement proof is roughly 3-5 days; a polished twelve-obstacle slice
roughly 4-8 weeks; offline 10-20-course release roughly 3-6 months. Editors,
asynchronous services and platform certification extend that. Live authoritative
multiplayer alone can add 4-8+ weeks and ongoing operations. These are planning
ranges, not quotes; revise after the compatibility and movement spikes.

A full internal editor is unnecessary before the slice: use Unity scene/prefab
authoring with JSON validation/export first. A safe player editor and publication
system are separate substantial products.

## Supplied starter archive intake

The user-supplied `Download Race-IQ-starter.zip` is in repository `main` commit
`d5181081806c0b2a9cc2800a8291198d479864a2` (blob
`38cc4a286850c8e479675b8becd89a289fd9ee6a`, SHA-256
`e9f625d9271912d5c8a8e8f79360b03c4b8c1138647d4a7baf6dc80ee02ab1e6`).
Its text files were inspected as proposed inputs, not executed or overlaid onto
the repository. It contains short planning documents, workflow instructions,
eight generic specialist-agent drafts and eight reference image files; it
contains no gameplay code or Unity project.

| Starter proposal | Adaptation to the current plan |
| --- | --- |
| Three-action movement, recovery and obstacle timing | Already covered by the POC and [game design](GAME-DESIGN.md); validate feel before expanding scope |
| Twelve obstacles and a 60-90 second course | Retain as the later R01-R12 slice, not the current three-obstacle POC |
| Casual assistance and separate competitive records; ghosts, editor and multiplayer | Keep the existing assistance profiles and phased backlog; none is added to the immediate POC |
| Competitor overview | Adapted as a preliminary [competitive analysis](COMPETITIVE-ANALYSIS.md); verify product and market claims before using them as evidence |
| Starter FR/NFR IDs and P00-P13 labels | Proposals, not replacements for the existing R01-R12 requirements, B00-B13 backlog or A0-A5 gates |
| Generic agents and Unity instructions | Reuse existing HVE and project guidance; defer dedicated specialists until a concrete need justifies one |
| Screenshot files | Research-only reference material of unverified provenance; not imported as game assets or redistributed here |

The starter's schedule and performance figures are unverified proposals, not
acceptance evidence. Its character, replay and networking concepts do not
establish working implementations. Use the existing [SDLC](SDLC.md) and
[test strategy](TEST-STRATEGY.md) to plan and verify later work.
