---
name: foundry-deploy-check
description: "Check whether a Foundry project will deploy and how environments differ, with Foundry Doctor doctor, preflight and compare. Use when the user asks \"Will this deploy?\", \"what differs between dev and prod?\" or \"which models retire soon?\". Do NOT use for application code quality (use foundry-lint)."
---

# Foundry deploy check

## Workflow

1. Offline first: `foundry-doctor doctor --local --format json`.
2. Signed in: `foundry-doctor preflight --format json` (read-only Azure calls; never deploys).
3. Environment drift: `foundry-doctor compare dev prod --format json`.
4. Model retirements: `foundry-doctor doctor --rules FND-LCM-* --format json` with the foundry-lifecycle pack enabled
   (`foundry-doctor packs enable foundry-lifecycle`); list a migration step per affected deployment. Rules that are not
   implemented yet report a not-implemented skip: say so, do not treat it as a pass.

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
