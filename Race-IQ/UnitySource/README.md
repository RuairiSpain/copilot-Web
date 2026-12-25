# Unity POC source

This is **source code, not a Unity project or a playable build**. Unity was not
available in the development environment. The Unity scripts, generated scene,
touch controls, collision behaviour and Web build have **not** been compiled or
tested in Unity. Only the engine-independent core has been checked with .NET.

The POC is separate from the planned twelve-obstacle vertical slice. It contains
source for a primitive character, run/variable jump/slide, a gap, swinging
hammer, moving platform, one checkpoint, finish, timer and recovery.

## Set up on your laptop

1. Install a licensed Unity 6.3 LTS editor with **Web Build Support** using Unity
   Hub or the Unity CLI. Keep your credentials in Unity's own sign-in flow.
2. Create a new **Universal 3D/URP** project outside this source folder. The
   exact editor patch and package versions have not yet been verified; record
   them after the project is successfully created.
3. In Package Manager, install or enable **Input System** and **Unity UI**.
   In Player settings, select the Input System as an active input handler and
   restart the editor if prompted.
4. Copy `UnitySource/Assets/RaceIQ` into the new project's `Assets/` directory.
   Let Unity import and compile it. Resolve any editor/package incompatibility
   before proceeding; this source has not yet been tested against Unity.
5. Select **Race IQ > Create POC Scene**. The command creates
   `Assets/RaceIQ/Generated/RaceIQ-POC.unity` and primitive materials. It asks
   before replacing an existing generated scene and before discarding unsaved
   scene changes. It reuses existing generated materials without replacing them.
6. Enter Play mode. Add the generated scene to a Web build profile, build and
   serve it using Unity's build-and-run option or a suitable local web server.
   Play it in a real browser; merely creating a build is not verification.

Unity generates the project settings, package lock, scene and `.meta` files.
Do not treat this source folder as an already-generated project. Preserve those
files in source control when the real project is established.

## Controls

| Action | Keyboard | On-screen |
| --- | --- | --- |
| Move | A/D or left/right arrows | LEFT / RIGHT |
| Jump; release early for a shorter jump | Space | JUMP |
| Slide | Shift or S | SLIDE |
| Return to latest checkpoint | Backspace | RECOVER |
| Restart | R | RESTART |

The race starts on movement or jump. The finish requires the checkpoint.
Falling below the course or using recovery returns to start or the checkpoint
after a delay; the race timer continues. Obstacles and timer reset on restart.

## Local core checks

The standalone test runner requires the .NET 11 SDK and no third-party test
packages. From the repository root:

```sh
dotnet run --project Race-IQ/tests/CoreChecks/CoreChecks.csproj
```

These checks cover the pure movement, race lifecycle and obstacle oscillation
logic. They do **not** verify Unity API compatibility, physics contacts,
generated scene geometry, input devices, rendering, browser performance or
physical mobile devices.

## Known gaps

- The project, package versions, Unity compilation, scene, Web build and
  real-device touch support need validation on the laptop.
- Platform carry, hammer contact, jump feel and course reachability need
  PlayMode and browser testing. The hammer currently uses a conservative
  bounds-based hit check; tune it after observing actual contacts.
- Touch layout and visual presentation are provisional; safe-area adjustment,
  reduced-motion options, gamepad, audio, ghosts, persistence and offline
  caching are not implemented.
- This POC does not yet implement the full documented hitch/pause policy or
  provide a fairness guarantee for competitive timings.
