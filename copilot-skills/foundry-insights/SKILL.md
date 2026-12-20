---
name: foundry-insights
description: "Analyse Foundry cost, latency, usage and hosted-agent sizing from aggregated telemetry with Foundry Insights (never reads prompts or completions; deploys nothing). Use when the user asks \"What is costing us?\", \"where is latency?\", \"is my hosted agent sized right?\", \"should we use a BFF?\" or \"build dashboards\". Do NOT use for pass/fail infrastructure validation (use foundry-deploy-check)."
---

# Foundry Insights

## Workflow

1. Check `insights.workspaceId` is set in `.foundry-doctor/config.yaml`; if not, ask for it (or use `--recorded <dir>`).
2. First run on a workspace: `foundry-doctor insights probe` to confirm attribute names.
3. Questions:
   - Cost: `foundry-doctor insights report --audience finops --out finops.html`.
   - Latency: `foundry-doctor insights query KQL-LAT-001 --format json` and `KQL-LAT-002`.
   - Sizing: `foundry-doctor insights advise sizing --agent <name> --vcpu <n> --memory-gib <n>` and
     `insights advise sessions --idle-timeout <minutes>`.
   - BFF: `foundry-doctor insights advise bff`.
   - Problems: `foundry-doctor insights check --idle-timeout <minutes> --format json`.
   - Dashboards: `foundry-doctor insights render --target workbook`, then print the deploy commands it gives. Never deploy.
4. Say that figures are estimates, user IDs are per-run hashes and small groups are hidden.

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
