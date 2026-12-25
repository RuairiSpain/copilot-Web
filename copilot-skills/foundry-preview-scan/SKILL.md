---
name: foundry-preview-scan
description: "Find preview API versions, Foundry-Features preview headers and pre-release Foundry SDKs, with file and line. Use when the user asks \"Will disabling preview features break us?\", \"where do we use preview APIs?\" or plans to turn off preview features on a Foundry project. Do NOT use for other code-quality questions (use foundry-lint)."
---

# Foundry preview scan

## Workflow

1. Run `foundry-doctor lint --packs lint-preview --profile prod --format json`.
2. If `foundry-doctor` is not installed, run the fallback: `python3 scripts/scan_preview_usage.py <repo> --json`
   (same rules FND-PRV-001..005; a parity test keeps them aligned).
3. For each finding, state the scope: project endpoint (FND-PRV-001/002: fails with HTTP 403 PreviewFeaturesDisabled when
   preview features are disabled), literal or variable (FND-PRV-003/004: review), dependency (FND-PRV-005).
4. Remind the user the setting does not cover ARM, account-level endpoints, Azure Policy, preview metrics or AI Search.

## Guardrails

- Skills hold no rules. Run the command, read its JSON, and summarise (Suite PRD S-01).
- Never paste secrets, prompts, completions or document content into the chat (S-02). Findings already redact values.
- Never run `fix --apply`, `retrieval-lab optimize --apply-to-dev` or any deploy command unless the user asked for it in
  the same turn (S-04).
- If `foundry-doctor` is not on PATH, give the install steps and stop (S-03):
  `bash foundry-doctor/scripts/install.sh <version>` (Linux/macOS) or `pwsh foundry-doctor/scripts/install.ps1 -Version <version>`.

## Output format

1. One-line verdict (for example: "2 blockers, 5 warnings; not ready for prod").
2. A table: severity, rule, location, fix. Errors first. At most 15 rows; say how many more.
3. At most three next steps, each a command or a concrete edit.
