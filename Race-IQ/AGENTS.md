# Race IQ development instructions

These instructions apply to Race IQ, not other projects in this repository.
Keep Race IQ game code under `Race-IQ/`.
Read `Race-IQ/README.md` and use `Race-IQ/planning/README.md` to locate the
relevant specifications before making changes. Paths here are relative to the
repository root. The Unity POC is unverified source, not a Unity project or
playable build; preserve that distinction until validated.

For substantial features, follow the process in `Race-IQ/planning/SDLC.md`: define
requirements and acceptance evidence, research uncertainty, plan, obtain human
approval, implement, independently review, resolve findings and update the
affected specifications. Use HVE Core's RPI skill when installed and available;
do not claim a plugin phase ran when it did not. Small fixes can use a
proportionate process.

Keep the current browser-first POC and future goals separate. The proposed
initial release is three offline-capable courses with personal-best ghosts;
the twelve-obstacle slice and twenty-course, editor and multiplayer ambitions
are later work unless explicitly reprioritised.

For each phase, use `feature/CrashSplash/<PhaseID-PhaseTitle>` for the branch
and PR title when the user requests a phase PR. Mark Unity-dependent work as
unvalidated and do not merge until the relevant Unity and browser checks have
passed. Document dependencies between stacked PRs and retarget them when their
prerequisites merge. Never create or push a branch or PR without a user request.

Requirements, acceptance evidence, code, tests and documentation must agree.
Keep engine or architecture decisions in `Race-IQ/planning/DECISIONS.md` or an ADR.
Report missing tools, unfinished validation and measured performance honestly.
Do not add secrets, third-party game assets without suitable rights, or invented
Unity project files. Follow the family-friendly, offline-first and original-art
constraints in the PRD.
