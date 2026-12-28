---
name: foundry-lint
description: "Check application code, agents, prompts, skills and pipelines for Foundry risks with Foundry Lint (repository only, no Azure sign-in), and propose mechanical fixes. Use when the user says \"check my code\", \"lint my agents or prompts\", \"can one user see another user's files?\" or \"fix the safe findings\". Do NOT use for deployed Azure state (use foundry-deploy-check or foundry-runtime-check)."
---

# Foundry Lint

## Workflow

1. Run `foundry-doctor lint --format json` (add `--changed` for a pull request, `--packs <pack>` for one area;
   `foundry-doctor packs list` shows the packs).
2. For isolation questions, run `--packs lint-isolation,lint-memory` and explain the backend-for-frontend pattern
   (`foundry-doctor insights advise bff`).
3. To explain a rule, run `foundry-doctor explain <rule-id>`; it lists related rules in other products.
4. "Fix the safe findings": run `foundry-doctor fix --classes safe --out fix.patch`, show the patch, and only apply it
   with `--apply` when the user asks in the same turn.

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
