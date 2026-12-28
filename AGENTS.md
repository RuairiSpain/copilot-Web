# Project instructions

Copilot Web is a Next.js app with a Node server (`server.ts`) and a WebSocket
layer over the GitHub Copilot SDK. The repository also contains separate
sub-projects (`foundry-doctor/`, `foundry-rules/`, `foundry-agents/`,
`hosted-agent-kit/`, `jev-byom/`, `routing-project/`, `sample-agents/`). Each has
its own tooling and CI workflow; a sub-project's own instruction file wins for
files inside it (for example `foundry-doctor/CLAUDE.md`).

## Commands (web app, repository root)

| Task | Command |
| --- | --- |
| Install | `npm ci` |
| Typecheck | `npm run typecheck` |
| Lint | `npm run lint` |
| Unit tests | `npm test` (Vitest) |
| End-to-end tests | `npm run test:e2e` (Playwright; needs `npx playwright install chromium`) |
| Build | `npm run build` |
| Database | `npx prisma migrate deploy`, `npm run prisma:generate` |

CI (`.github/workflows/ci.yml`) runs migrate, typecheck, lint, unit tests, e2e
and build, in that order, against a Postgres service. Run typecheck, lint and
unit tests before proposing a change to the web app.

## Layout

- `src/app`: Next.js routes and API handlers.
- `src/server`: session manager, WebSocket server, GitHub-backed file system, permission modes.
- `src/components`, `src/lib`, `src/auth.ts`: UI, helpers, authentication.
- `prisma/`: schema and migrations. `tests/`, `e2e/`: unit and end-to-end tests.

## Rules

- Never read, print or commit secrets or `.env` files. `.env.example` lists the variables.
- Do not skip, weaken or delete a test to get a passing run.
- Do not force-push, and do not commit, push or open a pull request unless asked.
- Match the style of the surrounding code; do not add dependencies the task does not need.

## Plan, then implement

The `egm-plan` and `egm-implement` skills described in `docs/egm/README.md`
are optional and do not replace the repository-wide HVE process below.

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
