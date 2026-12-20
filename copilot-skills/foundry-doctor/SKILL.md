---
name: foundry-doctor
description: "Umbrella Foundry Doctor Suite skill: decide which Foundry checks to run (Lint, Doctor, Insights, Retrieval Lab) and summarise blockers first. Use when the user asks \"Is this repo ready for production on Foundry?\", \"check my Foundry project\" or \"what are the top risks?\". Do NOT use for a single-area question that a specific foundry-* skill covers."
---

# Foundry Doctor (umbrella)

## Workflow

1. Run `foundry-doctor lint --profile prod --format json --out .foundry-doctor/out/lint.json`.
2. If the user is signed in to Azure (`az account show` succeeds) and `azure.yaml` exists, also run
   `foundry-doctor doctor --profile prod --format json --out .foundry-doctor/out/doctor.json`. Otherwise run it with `--local`.
3. Read both JSON reports. Group findings by product (Lint, Doctor), blockers (error) first.
4. If any finding has `fixClass: safe`, offer `foundry-doctor fix --classes safe` (patch only) as a next step.
5. For a WAF evidence pack, run `foundry-doctor assess waf --include .foundry-doctor/out/lint.json --evidence-pack`.

Route single-area questions to: foundry-lint (code), foundry-deploy-check (will it deploy), foundry-runtime-check
(failing agent), foundry-insights (cost, latency), foundry-retrieval-lab (search quality), foundry-preview-scan
(preview features).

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
