# Lint false-positive survey (Suite PRD section 15)

Date: 2026-12-20. Binary: this branch. Command, per codebase:

```
foundry-doctor lint <dir> --profile prod --packs lint-preview,lint-security,lint-app,lint-agents,lint-memory,\
lint-isolation,lint-lifecycle,lint-fit,lint-publish,lint-pipeline,lint-observability,lint-retrieval --format json
```

Codebases: seven real projects in the `copilot-Web` monorepo (`foundry-agents`, `hosted-agent-kit`, `sample-agents`,
`routing-project`, `jev-byom`, `demos`, `Teams-Voice-Meeting`), 643 files in total.

## First run: 197 findings

Findings were read one by one. False positives, and the change made:

| Rule | False positives | Cause | Change |
|---|---|---|---|
| FND-ISO-008 | 38 | The kit's own `/v1/agents/{agent}/invocations` API and a docstring | Require a Foundry project endpoint within 10 lines |
| FND-ISO-007 | 18 | Fake session IDs in contract tests | Code rules skip test paths |
| FND-ISO-012 | 17 | FastAPI route decorators with `/sessions/{id}` | Match HTTP client calls only |
| FND-HOST-007 | 9 | A lookup table mapping error codes | Require retry or wait handling within 6 lines |
| FND-AGT-009 | 4 | README files under `agents/` | Exclude README, CHANGELOG and docs |
| FND-AGT-003 | 4 | `tools` of prompt agents (not toolboxes) | Scope the query to services with `host: azure.ai.toolbox` |
| FND-AGT-001 | 3 | Entra bearer tokens for calling Foundry itself | Narrow paths to agents/tools; ignore Azure token acquisition |
| FND-SEC-016, FND-APP-008 | 3 | Test files | Code rules skip test paths |
| FND-AGT-005 | 1 | A JSON schema description | Ignore description lines |
| FND-AGT-010 | 1 | `{context.agent_name}` attribute access | Match bare variable names only |
| FND-APP-003 | 1 | A polling loop, not a throttling retry | Require 429, RateLimit, Retry-After or throttling nearby |
| FND-SEC-015 | 1 | A labelled demo secret | Treat demo and letters-only values as placeholders |

## Second run: 60 findings

All 60 were read. Each matches its rule's definition (for example `DefaultAzureCredential` in production code, Python
images without `PYTHONNOUSERSITE=1`, model calls without timeouts or output limits, prompt files without refusal
guidance). No rule exceeds the 20% false-positive budget on this set.

Limits of this survey: the projects share an author and style, and several rules (memory, publishing, retrieval) had
few or no matches, so their precision is unmeasured. Rules marked UNVERIFIED in their catalogue notes stay at info
regardless. Re-run the survey on external repositories before raising any severity.
