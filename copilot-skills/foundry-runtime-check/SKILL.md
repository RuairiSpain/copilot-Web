---
name: foundry-runtime-check
description: "Diagnose a failing Foundry agent or project at run time with foundry-doctor runtime (read-only). Use when the user asks \"Why is my agent failing?\", \"why do I get 401/403/429?\" or \"is my project healthy?\". Do NOT use for cost or latency analysis (use foundry-insights)."
---

# Foundry runtime check

## Workflow

1. Run `foundry-doctor runtime --format json` (needs Azure sign-in; read-only).
2. Report failing checks first with the rule's recommendation; quote evidence as given (it is redacted).
3. For isolation questions (FND-ISO-001), explain that end users should not hold data roles on the project and that a
   backend-for-frontend should own sessions.
4. Skipped checks are not passes: list what was skipped and the missing capability.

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
