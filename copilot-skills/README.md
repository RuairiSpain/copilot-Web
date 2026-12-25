# Foundry Doctor Suite: GitHub Copilot skills

Seven skills that call the suite's commands and summarise their JSON (Suite PRD 10.6). They hold no rules.

| Skill | Calls |
|---|---|
| `foundry-doctor` | routes to the skills below |
| `foundry-preview-scan` | `lint --packs lint-preview`; falls back to `scripts/scan_preview_usage.py` |
| `foundry-lint` | `lint`, `fix`, `explain` |
| `foundry-deploy-check` | `doctor`, `preflight`, `compare` |
| `foundry-runtime-check` | `runtime` |
| `foundry-insights` | `insights *` |
| `foundry-retrieval-lab` | `retrieval-lab *` |

Install: copy a skill folder into `.github/skills/` of your repository (or your skills registry). Each installs separately.

Checks: `python3 copilot-skills/check_skills.py` (structure and scripted prompts) and
`FOUNDRY_DOCTOR_BIN=<path> pytest copilot-skills/tests` (preview-scan parity with the Go binary).
