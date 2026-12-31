# Test cleanup campaign ledger

## Campaign base

- Remote: `origin` (`https://github.com/RuairiSpain/copilot-Web`)
- Default branch: `main` (`gh repo view --json defaultBranchRef`)
- Fetched base revision: `109b658d0240d8cb3ed617d0c9f5149d178c631f`
- Working branch: `test-cleanup-discovery`
- Discovery PR: `RuairiSpain/copilot-Web#114` (open; no merge SHA yet)
- Inventory is pinned to the fetched base revision, not to later working-tree state.
- No cleanup, test, fixture, CI, or release changes are authorised in discovery P1.
- The campaign design and review are included on this isolated branch as scope and decision context. The branch contains no unrelated CI-tuning changes.
- AC-5: no changes from the original user worktree are included. No cleanup, test, fixture, CI, or release changes were made.
- No deletions or consolidations are recorded as completed. Test and fixture line delta is not applicable because those paths are untouched.

## Discovery method and result

The following tracked-tree and repository searches were used at the pinned base:

```text
gh repo view --json defaultBranchRef
git fetch origin main
git rev-parse FETCH_HEAD
git ls-tree -r --name-only 109b658d0240d8cb3ed617d0c9f5149d178c631f
git ls-tree -r --name-only 109b658d0240d8cb3ed617d0c9f5149d178c631f | grep -Ei '(^|/)(tests?|__tests__|e2e|spec|fixtures?|mocks?|testdata)(/|$)|(^|/)[^/]*\.(test|spec)\.[^/]+$|(^|/)(vitest|jest|playwright|pytest|tox|cypress)(\.|/|$)' | grep -vE '(^|/)\.env([^/]*$|/)' | grep -v '^\.hve-core/' | awk -F/ 'NF==1 {print $1; next} NF==2 {print $1 "/" $2; next} {print $1 "/" $2 "/" $3}' | sort -u
git ls-tree -r --name-only 109b658d0240d8cb3ed617d0c9f5149d178c631f | grep -E '(^|/)(AGENTS\.md|CLAUDE\.md|package\.json|go\.mod|Cargo\.toml|pyproject\.toml|pytest\.ini|tox\.ini|Makefile|pom\.xml|build\.gradle[^/]*|vitest\.config\.[^/]+|playwright\.config\.[^/]+|jest\.config\.[^/]+|\.gitmodules)$|(^|/)\.github/workflows/[^/]+$'
git grep -n -I -E 'npm (test|run test)|pytest|go test|dotnet test|make test|check_skills|unittest|playwright test|vitest run|test:e2e' 109b658d0240d8cb3ed617d0c9f5149d178c631f -- .github/workflows scripts tools '**/Makefile' '**/pyproject.toml' '**/package.json' '**/go.mod' ':!**/.env*' ':!.hve-core/**'
git grep -l -I -E '(^|[[:space:]])(from pytest|import pytest|import unittest|testing\.T|func Test[A-Z]|describe\(|it\(|test\(|@Test|using Xunit|using NUnit|Invoke-Pester|Describe[[:space:]]|Should -)' 109b658d0240d8cb3ed617d0c9f5149d178c631f -- '*.py' '*.go' '*.js' '*.mjs' '*.cjs' '*.ts' '*.tsx' '*.cs' '*.ps1' ':!.hve-core/**' ':!**/.env*'
git ls-tree -r --name-only 109b658d0240d8cb3ed617d0c9f5149d178c631f | grep -Ei '(^|/)(vendor|vendored|generated|gen|dist|build|node_modules|__generated__)(/|$)|(^|/)[^/]*(generated|snapshot|vendored)[^/]*$' | grep -v '^\.hve-core/' | grep -vE '(^|/)\.env([^/]*$|/)' | sort -u
git ls-tree -r --name-only 109b658d0240d8cb3ed617d0c9f5149d178c631f -- .hve-core | grep -Ei '(^|/)(tests?|__tests__|e2e|spec|fixtures?|mocks?|testdata)(/|$)|(^|/)[^/]*\.(test|spec)\.[^/]+$|(^|/)[^/]*_test\.[^/]+$'
git ls-tree 109b658d0240d8cb3ed617d0c9f5149d178c631f -- hve-core-main.zip 'Download Race-IQ-starter.zip' .gitmodules
git ls-tree -r 109b658d0240d8cb3ed617d0c9f5149d178c631f | awk '$1=="160000" {print $0}'
```

Observed runner/config references include root Vitest and Playwright, Node's built-in test runner in `fcc-ghcc-spoke`, Python `pytest`/`unittest`, Go tests, Race IQ's `CoreChecks` invocation, Foundry Rules' fixture-check script, and the standalone EGM sync script. Relevant workflow and project references are recorded per subsystem below. The tracked-tree search found no gitlink/submodule entries. Additional path-name searches found the tracked vendored schema tree `foundry-doctor/schemas/vendor/azd/**`, the contract snapshot `hosted-agent-kit/tests/contract/openapi.snapshot.json`, the HVE snapshot `.hve-core/**` and its archive `hve-core-main.zip`, and the Race IQ archive `Download Race-IQ-starter.zip`; these are classified below and were not opened. No `.env` file or secret was read or printed.

Root `AGENTS.md` and applicable nested instructions (`Race-IQ/AGENTS.md`, `foundry-doctor/AGENTS.md` and `CLAUDE.md`, `foundry-agents/AGENTS.md`, `sample-agents/AGENTS.md`, and `.github/instructions/race-iq.instructions.md`) were inspected. Root and project manifests, runner configurations, CI references, and project-boundary evidence were searched or inspected where cited. The source/test implementations have not been comprehensively read: entries remain `blocked` unless and until the exact production and test areas are read and their contracts mapped. A blocked entry is not a claim that its tests are checked or redundant.

## Subsystems

### WEB-UNIT

- **ID:** `WEB-UNIT`
- **root:** `.`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree, config, runner, and test-API searches above; `package.json`, `vitest.config.ts`, `.github/workflows/ci.yml`.
- **production paths:** `src/**`, `server.ts`, `prisma/**`, and root `infra/**` are candidates; not yet read.
- **contracts and retained tests:** `tests/**/*.test.ts` is configured for Vitest with `tests/setup.ts`; no production/test source contract mapping has been made in P1.
- **packet paths:** `tests/**`, `src/**`, `server.ts`, `prisma/**`, `infra/**`, `package.json`, `vitest.config.ts`, `.github/workflows/ci.yml`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tree and runner searches completed; no application tests run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because production and test sources have not been read subsystem-wide. Read the root application code and tests in a separately approved cleanup packet, map each retained contract, and include database-backed tests as a distinct boundary. Owner: `@RuairiSpain`.

### WEB-E2E

- **ID:** `WEB-E2E`
- **root:** `e2e/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; `playwright.config.ts`, root `package.json`, `.github/workflows/ci.yml`.
- **production paths:** `src/app/**`, `src/server/**`, and root app startup configuration are candidates; not yet read for this suite.
- **contracts and retained tests:** `e2e/**` is configured as a serial, one-worker Playwright project with global setup and shared authenticated state; no scenario/source mapping made.
- **packet paths:** `e2e/**`, `playwright.config.ts`, `.github/workflows/ci.yml`, root `package.json`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Runner configuration and CI references inspected; browser suite not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because E2E setup, test scenarios, and the production contracts they exercise have not been read together. Read and map them before considering any consolidation. Owner: `@RuairiSpain`.

### WEB-EGM-SYNC

- **ID:** `WEB-EGM-SYNC`
- **root:** `tests/test_egm_sync.py`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree and test-API searches above; `.github/workflows/egm-sync.yml` explicitly runs `python3 -B tests/test_egm_sync.py`.
- **production paths:** The workflow's implementation/consumer path has not yet been traced.
- **contracts and retained tests:** The standalone Python test is outside the root Vitest include pattern. Its contract has not been read.
- **packet paths:** `tests/test_egm_sync.py`, `.github/workflows/egm-sync.yml`, and the as-yet-untraced implementation path.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Workflow reference inspected; standalone test not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because the test's implementation owner and contract are not established. Trace its workflow and production consumer before review. Owner: `@RuairiSpain`.

### CORA-MLOPS-INFRA

- **ID:** `CORA-MLOPS-INFRA`
- **root:** `Cora-MLOps/infra/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/test-API searches above; `Cora-MLOps/infra/README.md` documents Bicep builds and `python3 -m unittest discover -s Cora-MLOps/infra/tests -v`.
- **production paths:** `Cora-MLOps/infra/**/*.bicep` and related parameters; not yet read.
- **contracts and retained tests:** `Cora-MLOps/infra/tests/**` is a unittest owner; no test/infra contract mapping made.
- **packet paths:** `Cora-MLOps/infra/tests/**`, `Cora-MLOps/infra/**/*.bicep`, `Cora-MLOps/infra/README.md`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** README runner commands inspected; Bicep and Python checks not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because Bicep production and unittest sources have not been read. Establish the exact runner/CI owner and map the assertions before any cleanup. Owner: `@RuairiSpain`.

### FOCUSED-AI-FINOPS

- **ID:** `FOCUSED-AI-FINOPS`
- **root:** `Focused-AI-FinOps/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `Focused-AI-FinOps/pyproject.toml`, `.github/workflows/unified-ai-finops-ci.yml`.
- **production paths:** `Focused-AI-FinOps/**/*.py` outside `tests/`, plus project configuration; not yet read.
- **contracts and retained tests:** `Focused-AI-FinOps/tests/**`; pytest configuration and CI references were found, but implementation and assertions were not read.
- **packet paths:** `Focused-AI-FinOps/tests/**`, `Focused-AI-FinOps/pyproject.toml`, `.github/workflows/unified-ai-finops-ci.yml`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Pytest runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because production and test sources are not mapped. Read the project and distinguish cloud/integration boundaries before proposing cleanup. Owner: `@RuairiSpain`.

### RACE-IQ

- **ID:** `RACE-IQ`
- **root:** `Race-IQ/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/test-API searches above; `Race-IQ/AGENTS.md`, `.github/instructions/race-iq.instructions.md`, `Race-IQ/UnitySource/README.md`.
- **production paths:** `Race-IQ/UnitySource/**` is source-only and explicitly unvalidated as a Unity project; not yet read for test contracts.
- **contracts and retained tests:** `Race-IQ/tests/CoreChecks/**` contains the `CoreChecks.csproj`; its documented invocation is `dotnet run --project Race-IQ/tests/CoreChecks/CoreChecks.csproj`. Test code was not read.
- **packet paths:** `Race-IQ/tests/**`, `Race-IQ/UnitySource/**`, `Race-IQ/AGENTS.md`, `.github/instructions/race-iq.instructions.md`, `Download Race-IQ-starter.zip`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Instructions and documented runner inspected; no .NET or Unity checks run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because the source remains unvalidated and test code was not read. The tracked starter ZIP is not opened; its contents and relation to this suite remain unknown. Preserve the source/validated-project distinction and map tests before cleanup. Owner: `@RuairiSpain`.

### TEAMS-VOICE-MEETING

- **ID:** `TEAMS-VOICE-MEETING`
- **root:** `Teams-Voice-Meeting/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `Teams-Voice-Meeting/pyproject.toml`, `.github/workflows` runner search.
- **production paths:** `Teams-Voice-Meeting/**/*.py` outside `tests/`; not yet read.
- **contracts and retained tests:** `Teams-Voice-Meeting/tests/**` with pytest configuration; no source/test mapping made.
- **packet paths:** `Teams-Voice-Meeting/tests/**`, `Teams-Voice-Meeting/pyproject.toml`, `Teams-Voice-Meeting/requirements.txt`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Pytest configuration inspected; no test command or CI invocation established by the runner search; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because production and tests have not been read and a CI owner was not established. Confirm execution path and map contracts before cleanup. Owner: `@RuairiSpain`.

### COPILOT-SKILLS

- **ID:** `COPILOT-SKILLS`
- **root:** `copilot-skills/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `.github/workflows/foundry-suite-ci.yml` references `copilot-skills/check_skills.py` and `copilot-skills/tests`.
- **production paths:** `copilot-skills/**` outside `tests/`; not yet read.
- **contracts and retained tests:** `copilot-skills/tests/**`, including the parity test; implementation and test assertions were not read.
- **packet paths:** `copilot-skills/tests/**`, `copilot-skills/check_skills.py`, `.github/workflows/foundry-suite-ci.yml`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** CI runner references inspected; script and tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because parity and skill-validation contracts have not been read. Read the checker and tests together before cleanup. Owner: `@RuairiSpain`.

### DEMOS

- **ID:** `DEMOS`
- **root:** `demos/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/test-API searches above; runner references searched across workflows and scripts.
- **production paths:** `demos/**` outside `tests/`; not yet read.
- **contracts and retained tests:** `demos/tests/**`; test API references found, but no runner invocation was established in the inspected CI/config search.
- **packet paths:** `demos/tests/**`, `demos/**` production and demo support files.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tracked paths and runner references searched; no demo test command run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because suite ownership, runner, and test/production contracts are unresolved. Identify the supported demo test invocation and read its inputs before cleanup. Owner: `@RuairiSpain`.

### FCC-GHCC-SPOKE

- **ID:** `FCC-GHCC-SPOKE`
- **root:** `fcc-ghcc-spoke/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `fcc-ghcc-spoke/package.json`, `.github/workflows/fcc-ghcc-spoke.yml`.
- **production paths:** `fcc-ghcc-spoke/*.js`, `fcc-ghcc-spoke/mock/**`; not yet read.
- **contracts and retained tests:** `fcc-ghcc-spoke/test/*.test.js` uses Node's built-in test runner; production and test files not read.
- **packet paths:** `fcc-ghcc-spoke/test/**`, `fcc-ghcc-spoke/mock/**`, `fcc-ghcc-spoke/package.json`, `.github/workflows/fcc-ghcc-spoke.yml`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Package and workflow test command references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because assertions and application behavior have not been inspected together. Read all test helpers, mock server and production consumers before considering consolidation. Owner: `@RuairiSpain`.

### FOUNDRY-AGENTS-CONTRACT

- **ID:** `FOUNDRY-AGENTS-CONTRACT`
- **root:** `foundry-agents/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `foundry-agents/AGENTS.md`, `Makefile`, root `pyproject.toml`, `azure.yaml`, `foundry-agents/.github/workflows/ci.yml` and `.github/workflows/foundry-suite-ci.yml`.
- **production paths:** `foundry-agents/azure.yaml` and `foundry-agents/**` outside root and agent `tests/` directories; not yet read.
- **contracts and retained tests:** `foundry-agents/tests/**` is the repo-level `azure.yaml` contract suite per nested instructions; files not read.
- **packet paths:** `foundry-agents/tests/**`, `foundry-agents/azure.yaml`, `foundry-agents/pyproject.toml`, `foundry-agents/Makefile`, applicable CI workflows.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Nested instructions and runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because configuration contracts and assertions have not been read. Preserve the root contract suite separately from independently built agent projects. Owner: `@RuairiSpain`.

### FOUNDRY-AGENTS-DEV-TEAM

- **ID:** `FOUNDRY-AGENTS-DEV-TEAM`
- **root:** `foundry-agents/agents/dev-team/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `foundry-agents/Makefile` agent test loop.
- **production paths:** `foundry-agents/agents/dev-team/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `foundry-agents/agents/dev-team/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### FOUNDRY-AGENTS-INVOCATIONS

- **ID:** `FOUNDRY-AGENTS-INVOCATIONS`
- **root:** `foundry-agents/agents/invocations-agent/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `foundry-agents/Makefile` agent test loop.
- **production paths:** `foundry-agents/agents/invocations-agent/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `foundry-agents/agents/invocations-agent/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### FOUNDRY-AGENTS-PROMPT-KB

- **ID:** `FOUNDRY-AGENTS-PROMPT-KB`
- **root:** `foundry-agents/agents/prompt-kb/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `foundry-agents/Makefile` agent test loop.
- **production paths:** `foundry-agents/agents/prompt-kb/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `foundry-agents/agents/prompt-kb/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### FOUNDRY-AGENTS-RESPONSES

- **ID:** `FOUNDRY-AGENTS-RESPONSES`
- **root:** `foundry-agents/agents/responses-agent/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `foundry-agents/Makefile` agent test loop.
- **production paths:** `foundry-agents/agents/responses-agent/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `foundry-agents/agents/responses-agent/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### FOUNDRY-DOCTOR

- **ID:** `FOUNDRY-DOCTOR`
- **root:** `foundry-doctor/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `foundry-doctor/AGENTS.md`, `foundry-doctor/CLAUDE.md`, `go.mod`, `.github/workflows/foundry-doctor-ci.yml`, `.github/workflows/foundry-suite-ci.yml`, `scripts/claude/verify-phase.sh`.
- **production paths:** `foundry-doctor/cmd/**`, `internal/**`, `pkg/**`, `rules/**`, `schemas/**`, `samples/**`; not yet read for test contracts.
- **contracts and retained tests:** Go `_test.go` files under `cmd/` and `internal/`, Python script tests under `scripts/claude/test_*.py`, `scripts/release/test_release_scripts.py` and `scripts/test_dependency_audit.py`, plus `foundry-doctor/test/**` fixtures/spikes; full mapping not made.
- **packet paths:** `foundry-doctor/**/*_test.go`, `foundry-doctor/test/**`, `foundry-doctor/scripts/**`, CI and verifier scripts; vendored schemas `foundry-doctor/schemas/vendor/azd/**`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Nested instructions, Go module, CI, and verifier references inspected; Go and phase checks not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because Go production, tests, fixtures, and generated/catalogue relationships have not been read together. Vendored `schemas/vendor/azd/**` is tracked upstream schema data, not independently classified as tests; retain its consumer/test relationship as an explicit review item. Follow Foundry Doctor's phase workflow in any later packet. Owner: `@RuairiSpain`.

### FOUNDRY-DOCTOR-EXTENSION

- **ID:** `FOUNDRY-DOCTOR-EXTENSION`
- **root:** `foundry-doctor/extension/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree and Go module/test-file searches above; nested `foundry-doctor/extension/go.mod`.
- **production paths:** `foundry-doctor/extension/**`; not yet read.
- **contracts and retained tests:** No test path was identified by the filename/directory searches; this is not proof that the nested module has no tests.
- **packet paths:** `foundry-doctor/extension/**`, especially its independent `go.mod` and any future-discovered test/build files.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tracked manifest and test-path searches completed; module tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because the independent Go module may not be covered by the root module's `go test ./...`; inspect the module's full tracked tree and CI ownership. Owner: `@RuairiSpain`.

### FOUNDRY-RULES

- **ID:** `FOUNDRY-RULES`
- **root:** `foundry-rules/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/runner searches above; `.github/workflows/foundry-rules.yml`, `foundry-rules/README.md`.
- **production paths:** `foundry-rules/.ps-rule/**` and associated catalogue/rule files; not yet read.
- **contracts and retained tests:** `foundry-rules/tests/**` contains fixtures, `expected.md`, and `Invoke-FixtureCheck.ps1`; README states CI runs the fixture checker and that this is not Pester. Assertions and rule sources were not read.
- **packet paths:** `foundry-rules/tests/**`, `foundry-rules/.ps-rule/**`, `foundry-rules/README.md`, `.github/workflows/foundry-rules.yml`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** README and CI runner references inspected; fixture checker not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because fixture expectations, runner, and rule behavior have not been read together. Preserve positive/negative fixture coverage until mapped. Owner: `@RuairiSpain`.

### HOSTED-AGENT-KIT

- **ID:** `HOSTED-AGENT-KIT`
- **root:** `hosted-agent-kit/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; root `pyproject.toml`, `.github/workflows/hack-ci.yml`, `.github/workflows/hack-publish.yml`.
- **production paths:** `hosted-agent-kit/src/hosted_agent_kit/**` outside client packages; not yet read.
- **contracts and retained tests:** `hosted-agent-kit/tests/{unit,contract,integration,load,samples}/**`; manual load runner `hosted-agent-kit/scripts/load_test.py`; paths and runner references identified, contracts not read.
- **packet paths:** Root Python source and `hosted-agent-kit/tests/{unit,contract,integration,load,samples}/**`, `hosted-agent-kit/scripts/load_test.py`, including tracked contract snapshot `hosted-agent-kit/tests/contract/openapi.snapshot.json`; root `pyproject.toml`, applicable CI workflows.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and CI runner references inspected; pytest suites not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because Python service contracts and unit/contract/integration/load tests have not been read together. The tracked OpenAPI snapshot is treated as generated/contract data and is not a cleanup candidate until its producer and consumers are established. Keep environment and integration boundaries distinct until evaluated. Owner: `@RuairiSpain`.

### HOSTED-AGENT-KIT-PYTHON-CLIENT

- **ID:** `HOSTED-AGENT-KIT-PYTHON-CLIENT`
- **root:** `hosted-agent-kit/clients/python/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/test-API searches above; `hosted-agent-kit/clients/python/pyproject.toml`, `hosted-agent-kit/tests/clients/test_python_client.py`.
- **production paths:** `hosted-agent-kit/clients/python/hosted_agent_kit_client/**`; not yet read.
- **contracts and retained tests:** Python client tests live under `hosted-agent-kit/tests/clients/**`; production and assertions not read.
- **packet paths:** `hosted-agent-kit/clients/python/**`, `hosted-agent-kit/tests/clients/**`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Package and test paths inspected; client tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because the separately packaged client and its shared test directory have not been mapped together. Confirm the test invocation and package ownership before cleanup. Owner: `@RuairiSpain`.

### HOSTED-AGENT-KIT-TYPESCRIPT-CLIENT

- **ID:** `HOSTED-AGENT-KIT-TYPESCRIPT-CLIENT`
- **root:** `hosted-agent-kit/clients/typescript/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; independent `package.json` and `.github/workflows/hack-ci.yml`.
- **production paths:** `hosted-agent-kit/clients/typescript/src/**`; not yet read.
- **contracts and retained tests:** `hosted-agent-kit/clients/typescript/test/**`, with its own Node package and lockfile; source and tests not read.
- **packet paths:** `hosted-agent-kit/clients/typescript/**`, applicable CI workflow.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Package and CI runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this separate TypeScript package and its test owner have not been read together. Confirm CI selection and map client behavior before cleanup. Owner: `@RuairiSpain`.

### HVE-AUDIT

- **ID:** `HVE-AUDIT`
- **root:** `hve-audit/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `hve-audit/pyproject.toml`, `.github/workflows/hve-audit-ci.yml`, `.copilot-tracking/hve-audit/implementation.md`.
- **production paths:** `hve-audit/src/**`; not yet read.
- **contracts and retained tests:** `hve-audit/tests/**`; pytest runner identified, source/test contracts not read.
- **packet paths:** `hve-audit/src/**`, `hve-audit/tests/**`, project manifest and CI workflow.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest, CI, and local HVE-audit tracking guidance inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because implementation and test code were not read. Preserve the project's explicit safety and evidence constraints during a later review. Owner: `@RuairiSpain`.

### JEV-BYOM

- **ID:** `JEV-BYOM`
- **root:** `jev-byom/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `jev-byom/pyproject.toml`, `jev-byom/scripts/smoke_test.py`, `.github/workflows/jev-byom.yml`.
- **production paths:** `jev-byom/**/*.py` outside `tests/`, plus `jev-byom/scripts/**`; not yet read.
- **contracts and retained tests:** `jev-byom/tests/**`; pytest runner identified, implementation and test sources not read.
- **packet paths:** `jev-byom/tests/**`, `jev-byom/scripts/smoke_test.py`, production Python source, requirements files, project manifest and CI workflow.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and CI runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because production and tests have not been read together. Read the project contracts and test fixture consumers before any cleanup. Owner: `@RuairiSpain`.

### PWC-KPI-FORECASTING

- **ID:** `PWC-KPI-FORECASTING`
- **root:** `pwc-kpi-forecasting/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `pwc-kpi-forecasting/pyproject.toml` and `.github/workflows/pwc-kpi-{forecasting,evaluator,fabric,image,infrastructure,operations}.yml`, which operate on the `pwc-kpi-forecasting/` project.
- **production paths:** `pwc-kpi-forecasting/src/**`; not yet read.
- **contracts and retained tests:** `pwc-kpi-forecasting/tests/**`, including operations, Spark/SQL, portal and Fabric-item test paths; no contract mapping made.
- **packet paths:** `pwc-kpi-forecasting/src/**`, `pwc-kpi-forecasting/tests/**`, fixtures, project manifest and all six `pwc-kpi-*.yml` workflows.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** CI test command references inspected, including its selected test invocations; no tests run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because source and tests have not been read. Preserve platform-specific and integration distinctions until equivalence is demonstrated. Owner: `@RuairiSpain`.

### RETRIEVAL-LAB

- **ID:** `RETRIEVAL-LAB`
- **root:** `retrieval-lab/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `retrieval-lab/pyproject.toml`, `.github/workflows/foundry-suite-ci.yml`, `foundry-doctor/AGENTS.md`.
- **production paths:** `retrieval-lab/**` outside `tests/`; not yet read.
- **contracts and retained tests:** `retrieval-lab/tests/**`; pytest suite referenced by Foundry suite verification, implementation and assertions not read.
- **packet paths:** `retrieval-lab/**`, `retrieval-lab/tests/**`, project manifest and suite workflow.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest, instruction and CI references inspected; pytest not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because retrieval and data-handling contracts have not been mapped to tests. Follow Foundry Doctor's suite requirements and keep data-access boundaries intact. Owner: `@RuairiSpain`.

### ROUTING-PROJECT

- **ID:** `ROUTING-PROJECT`
- **root:** `routing-project/decision-router/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `routing-project/decision-router/pyproject.toml`, `.github/workflows/routing-project.yml`.
- **production paths:** `routing-project/decision-router/**` outside tests; not yet read.
- **contracts and retained tests:** `routing-project/decision-router/tests/**`; tracked test-data candidates `routing-project/dataset-v31/routing_v31_test.jsonl` and `routing-project/dataset-v31/routing_v31_test_ood_templates.jsonl`; pytest runner identified, but production/test and dataset-consumer contracts are not read.
- **packet paths:** `routing-project/decision-router/**`, `routing-project/dataset-v31/routing_v31_test.jsonl`, `routing-project/dataset-v31/routing_v31_test_ood_templates.jsonl`, project manifest and requirements files.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and CI runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because production, tests and test-data consumers have not been read together. Read production code before tests, trace both datasets' consumers, and map the standalone package contract before cleanup. Owner: `@RuairiSpain`.

### SAMPLE-AGENTS-CONTRACT

- **ID:** `SAMPLE-AGENTS-CONTRACT`
- **root:** `sample-agents/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; subsystem maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner/test-API searches above; `sample-agents/AGENTS.md`, `Makefile`, root `pyproject.toml`, `azure.yaml`, `.github/workflows/sample-agents-ci.yml`.
- **production paths:** `sample-agents/azure.yaml` and `sample-agents/**` outside root and agent test directories; not yet read.
- **contracts and retained tests:** `sample-agents/tests/**` is the repo-level `azure.yaml` contract suite per nested instructions; files not read.
- **packet paths:** `sample-agents/tests/**`, `sample-agents/azure.yaml`, `sample-agents/pyproject.toml`, `sample-agents/Makefile`, applicable CI workflows.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Nested instructions and runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because configuration contracts and assertions have not been read. Preserve root contract tests separately from independently packaged agents. Owner: `@RuairiSpain`.

### SAMPLE-AGENTS-DEV-TEAM

- **ID:** `SAMPLE-AGENTS-DEV-TEAM`
- **root:** `sample-agents/agents/dev-team/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `sample-agents/Makefile` agent test loop.
- **production paths:** `sample-agents/agents/dev-team/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `sample-agents/agents/dev-team/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### SAMPLE-AGENTS-INVOCATIONS

- **ID:** `SAMPLE-AGENTS-INVOCATIONS`
- **root:** `sample-agents/agents/invocations-agent/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `sample-agents/Makefile` agent test loop.
- **production paths:** `sample-agents/agents/invocations-agent/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `sample-agents/agents/invocations-agent/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### SAMPLE-AGENTS-PROMPT-KB

- **ID:** `SAMPLE-AGENTS-PROMPT-KB`
- **root:** `sample-agents/agents/prompt-kb/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `sample-agents/Makefile` agent test loop.
- **production paths:** `sample-agents/agents/prompt-kb/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `sample-agents/agents/prompt-kb/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### SAMPLE-AGENTS-RESPONSES

- **ID:** `SAMPLE-AGENTS-RESPONSES`
- **root:** `sample-agents/agents/responses-agent/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; package maintainer not verified)
- **inventory and discovery commands:** Common tree/config/runner searches above; independent `pyproject.toml`; `sample-agents/Makefile` agent test loop.
- **production paths:** `sample-agents/agents/responses-agent/**` excluding its test files; not yet read.
- **contracts and retained tests:** Agent-local tests and pytest config are candidates; exact source/test relationship not read.
- **packet paths:** `sample-agents/agents/responses-agent/**`, its `pyproject.toml`, lockfile and tests.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Manifest and Makefile runner references inspected; tests not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this independently built package's production and test contracts are unread. Review it independently of the other agent projects. Owner: `@RuairiSpain`.

### HVE-CORE-SNAPSHOT

- **ID:** `HVE-CORE-SNAPSHOT`
- **root:** `.hve-core/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (repository maintainer; upstream/snapshot route unresolved)
- **inventory and discovery commands:** Tracked path-name and test-like path searches were run under `.hve-core/`; snapshot content was not opened. Tracked archive path: `hve-core-main.zip`.
- **production paths:** `.hve-core/**` is the exact tracked HVE snapshot; not read or modified.
- **contracts and retained tests:** Test-like paths are present within the snapshot, including `.hve-core/.github/skills/session-log-canvas-update/tests/**` and `.hve-core/docs/docusaurus/e2e/**`; the snapshot's full test-owner structure and contracts remain unreviewed.
- **packet paths:** `.hve-core/**` and tracked archive `hve-core-main.zip`; no snapshot or archive content is opened or changed.
- **changes and evidence:** None. Exact snapshot preservation observed.
- **checks:** Tree-path classification only; no HVE snapshot tests run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked by the design's explicit requirement for an upstream or approved snapshot-update route before HVE tests can be checked. Do not edit the tracked snapshot in place. Owner: `@RuairiSpain`.

### UNKNOWN-JAVA-DISCOVERY-IQ

- **ID:** `UNKNOWN-JAVA-DISCOVERY-IQ`
- **root:** `Java Discovery IQ/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; project maintainer not verified)
- **inventory and discovery commands:** Base tracked-tree enumeration and manifest, test-path, CI, and test-API searches above.
- **production paths:** `Java Discovery IQ/**`; project boundary and source not yet read.
- **contracts and retained tests:** No conventional test path, runner manifest, or test API was identified by the recorded searches; absence is not confirmed.
- **packet paths:** `Java Discovery IQ/**`.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tree and broad test/config searches completed; project-specific checks not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because this tracked top-level project was not established as test-free and its full project boundary was not inspected. Inspect its tracked files and CI references before excluding it from the test-owner inventory. Owner: `@RuairiSpain`.

### UNKNOWN-ROOT-INFRA

- **ID:** `UNKNOWN-ROOT-INFRA`
- **root:** `infra/`
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; project maintainer not verified)
- **inventory and discovery commands:** Base tracked-tree enumeration and manifest, test-path, CI, and test-API searches above.
- **production paths:** `infra/**`; project boundary and source not yet read.
- **contracts and retained tests:** No separate conventional test directory or runner was identified; root web tests may consume infrastructure, but that relationship has not been checked.
- **packet paths:** `infra/**`, root web tests and root deployment workflows.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tree and broad test/config searches completed; infrastructure checks not run.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because the boundary between root web infrastructure, deployment checks, and any unrecognized tests is unresolved. Inspect the tracked infra tree and workflow consumers before closure. Owner: `@RuairiSpain`.

### UNKNOWN-OTHER-ROOTS

- **ID:** `UNKNOWN-OTHER-ROOTS`
- **root:** `Cora-MLOps/`, `docs/`, `prisma/`, `tools/`, `scripts/`, and other tracked top-level paths without a separately identified conventional test owner
- **status:** `blocked`
- **owner:** `@RuairiSpain` (campaign owner; project maintainers not verified)
- **inventory and discovery commands:** Base tree enumeration, test-like path search, test-API search, manifest search, and CI/script runner search above.
- **production paths:** Listed candidate roots and any consumers identified by future source tracing; not yet read as a complete boundary.
- **contracts and retained tests:** `Cora-MLOps/infra/tests/**` is separately inventoried above; `scripts/` and `tools/` can contain runners or implementation helpers, and root `prisma/**` is assigned to `WEB-UNIT`. Other test ownership is not asserted absent.
- **packet paths:** The exact listed roots and any future-discovered test/config/CI paths within them.
- **changes and evidence:** None. No candidate removal evaluated.
- **checks:** Tracked paths and broad searches completed; no claim that these roots are test-free.
- **line delta:** Not applicable; test and fixture paths untouched.
- **PR and merge/revert SHA:** Not yet.
- **risks and next action:** Blocked because broad search results do not replace full project-boundary inspection for roots with no conventional test marker. Reconcile each listed path against manifests, scripts, CI, and test API references before marking any area checked. Owner: `@RuairiSpain`.
