# Repository-wide development process

These are shared lifecycle defaults for this monorepo. More specific
instructions, domain workflows and security/testing requirements in nested
`AGENTS.md`, `.github/instructions/`, project skills and user requests remain
in force; this process complements rather than replaces them.

For substantial changes, use the installed HVE Core RPI skill:

1. Plan the scoped change and acceptance evidence; research only unresolved
   questions and critique material assumptions.
2. Obtain user approval before implementation when the plan has meaningful
   scope, architecture or behavioural decisions.
3. Implement incrementally, running targeted tests and recording actual
   validation and deviations.
4. Review the diff against the plan in a fresh context when available, address
   findings, then update affected specifications and documentation.

Use the proportionate version for trivial fixes. If HVE Core is unavailable,
say so and follow this lifecycle manually; never claim an RPI phase or review
ran when it did not. Prefer the installed, repository-configured snapshot; do
not add another marketplace, extension or customization copy that duplicates
the same HVE skills and agents.

For Race IQ work, start with `Race-IQ/AGENTS.md` and the document map at
`Race-IQ/planning/README.md`. Read only the specifications relevant to the
requested work; the directory contains both current POC and future plans.

Install the exact HVE snapshot supplied as `hve-core-main.zip` by running
`python3 tools/setup-hve-core.py` after that file is present in the checkout.
The installer verifies the recorded SHA-256 and safe archive paths, extracts
into ignored `.hve-core/`, and refuses to replace an existing copy. The
repository's `.github/copilot/settings.json` enables its local marketplace.
Start a new Copilot session after setup and verify `/rpi` and `/code-review`
are available. See `Race-IQ/planning/SDLC.md` for the reviewed source identity
and limitations.

HVE workflow artefacts in `.copilot-tracking/` may be committed for future
sessions. Review them before committing; exclude credentials, personal data,
and sensitive session transcripts.
