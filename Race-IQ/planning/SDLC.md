# Race IQ SDLC and HVE Core adoption

## Status and scope

The repository user-level Copilot CLI has the HVE Core `hve-core` plugin enabled
from a local copy of the supplied archive. The project configuration points
future Copilot hosts at `.hve-core/`, which is extracted from the pinned root
archive using `python3 tools/setup-hve-core.py`. That checkout-local copy must
exist for the project marketplace setting to load. Plugin installation does not
prove that an RPI workflow was used for a particular change.

This project lives inside the larger `copilot-Web` repository. A nested
`Race-IQ/.github/` is not a substitute for repository-root GitHub Actions or
repository-level custom-agent configuration. `Race-IQ/AGENTS.md` provides
project-scoped guidance; actual discovery depends on the Copilot host and
working directory. Do not alter unrelated applications or global Copilot
configuration without approval.

## Snapshot identity and installation

The installed source is `hve-core-main.zip` from repository `main` commit
`b05fcf669939db3792ac63017190a574f8959fe1`, blob
`c74a5639cba9f7f3a09666aa147cd0f83cdd420d`, SHA-256
`38effa6069964cc9f4b7621ea2b13ddd779eb8536b7e3220f4966c874ed5e51c`.
Its root manifest, all bundled plugin manifests and marketplace catalog report
version `3.2.2`, despite the archive README also describing a published v4.0.0.
This is the supplied main snapshot, not the v4.0.0 release; do not call it
version 4.0.0 or claim release attestations. It declares the upstream MIT
license. The enclosing repository commit and archive hash pin our copy, but
do not prove which upstream commit produced the ZIP.

The Copilot CLI installation was performed from a persistent, local snapshot
directory, registered as the `hve-core` marketplace. `hve-core@hve-core` is
enabled; `copilot plugin list` reports version 3.2.2 and `copilot skill list`
discovers `rpi`, `code-review` and `hve-setup`. A new Copilot session is
required to load it. The CLI's other plugins were left unchanged.

The setup script rejects a nonmatching archive SHA, unsafe paths, symlinks,
duplicate files, oversized archives, mismatched manifests and an existing
destination. It extracts to ignored `.hve-core/` and does not execute HVE
scripts. The project-level `.github/copilot/settings.json` declares this local
directory marketplace and enables only the full `hve-core` plugin. Do not
combine it with focused HVE packages or another marketplace/extension route.

The archive was structurally inspected: safe ZIP paths, MIT license, plugin
manifests, skill/rule/agent lists, no manifest-declared hooks or MCP servers.
The full `hve-core` also includes Copilot extension entrypoints for RPI Workflow,
Session Log and Code Review canvases. Those entrypoints are code; keep
installation limited to this supplied reviewed snapshot and review new archives
before updating. Actual canvas operation and VS Code host discovery still need
validation in a new session/client.

## Workflow for significant features

Use the installed snapshot's RPI commands and supported options. Its bundled
`docs/rpi/README.md` describes Plan, Implement, Review and Follow-up, with
optional Challenge, Research, Critique and Refine. For Race IQ:

1. Establish the player need, requirement IDs, scope and acceptance evidence.
   Challenge assumptions and research Unity APIs or other open questions.
2. Plan the smallest coherent change and independently critique material design
   decisions. Obtain human approval before implementation.
3. Implement with targeted tests, and record deviations and blocked checks.
4. Review the actual change against the accepted plan in fresh context where
   supported. Resolve findings or explicitly record approved deferrals.
5. Update the requirements, design, architecture and test documentation affected
   by the change; trace each requirement to implementation and evidence.

Use this process proportionately: a typo does not need a full research project.
If the plugin is unavailable, state that fact and use an explicitly described
manual process; never label manual work as an HVE run.

For work informed by the supplied starter, give the HVE workflow the
[starter intake](RESEARCH.md#supplied-starter-archive-intake), relevant
requirements and backlog IDs, and the [competitive analysis](COMPETITIVE-ANALYSIS.md)
when applicable. Treat the starter's new IDs, estimates and proposed agents as
inputs rather than approved replacements. Include open Unity validation and
source-verification gaps in the resulting plan and handoff.

## Artefacts and traceability

HVE documentation describes workflow artefacts under `.copilot-tracking/`.
Use the repository-root `.copilot-tracking/`, not a nested Race IQ directory.
The repository does not ignore the directory, so reviewed workflow artefacts
can be committed for later sessions. They become available in other checkouts
and hosted sessions only after they are committed and present on the checked-out
branch. Review files before committing; exclude sensitive session transcripts,
credentials and personal data. Record durable requirements, decisions and
relevant acceptance evidence in the versioned Race IQ documents and link them
from `Race-IQ/planning/README.md` as needed.
Record the approved plan, requirement IDs, code/test locations, evidence and
open findings in the phase PR or other explicitly approved durable artefact.

For every substantial change maintain a traceability table:

| Requirement | Implementation | Evidence | Status |
| --- | --- | --- | --- |
| Existing PRD or newly assigned ID | Actual files/components | Test, playthrough or benchmark and result | Passed, failed, blocked or not run |

These are process requirements, not currently automated enforcement. Add CI,
documentation checks and PR templates only after the actual Unity project,
repository scope and available validation tools are established.

## Phase branches and acceptance

Use `feature/CrashSplash/<PhaseID-PhaseTitle>` as the branch and PR title when
requested. Keep PRs small, identify prerequisites, and label any work awaiting
Unity validation **do not merge**. When phases depend on one another, base each
on its prerequisite branch and target its PR to that branch; retarget to `main`
after the prerequisite is merged. Do not build a long chain of speculative
physics or rendering changes on an unvalidated controller.

For every phase, distinguish standalone C# checks from Unity EditMode/PlayMode,
Web build, browser, physical-device, accessibility and performance evidence.
Unity code must compile and the relevant playthroughs must pass before its PR
can merge. The current POC source is not Unity-validated.

## Specialist extensions

Do not pre-create a large competing set of generic agents. After inspecting the
installed HVE release, add a focused game-specific specialist only when a
concrete repeated need is not covered; document its scope and discovery path.
Potential areas include Unity physics, animation, level design, mobile UX,
performance and gameplay QA. Security and privacy remain requirements even when
no specialised agent is installed.

## Milestones

The immediate POC is one primitive character, run/jump/slide, a gap, hammer,
moving platform, checkpoint and finish. The next proposed player-validated
release is browser-first, offline-capable single-player with three courses and
personal-best ghosts. Native mobile builds, more courses, multiplayer and a
community editor remain later milestones. The existing twelve-obstacle slice
and twenty-course roadmap are longer-term design goals, not completed features.

The [competitive analysis](COMPETITIVE-ANALYSIS.md) is preliminary; direct
source verification and engine/Unity validation are still outstanding.
Product and design specifications already exist; revise them only when a
concrete approved change requires it.
