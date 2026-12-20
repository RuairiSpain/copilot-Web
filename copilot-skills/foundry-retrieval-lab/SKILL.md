---
name: foundry-retrieval-lab
description: "Create a golden set and measure Azure AI Search precision, recall and NDCG, compare runs, and plan cheaper or faster index variants with Foundry Retrieval Lab. Use when the user says \"create a golden set\", \"measure search quality\" or \"can my index be cheaper?\". Do NOT use for infrastructure checks (use foundry-deploy-check)."
---

# Foundry Retrieval Lab

## Workflow

1. If `retrieval-lab` is missing: `pip install "foundry-retrieval-lab[search]"`.
2. New golden set: `retrieval-lab init`, then explain labels 0-4 (0 not relevant ... 4 perfect; >= 2 counts as relevant),
   and that labels use document keys, not chunk IDs.
3. `retrieval-lab validate`, then `retrieval-lab run` (read-only). Report metrics at k and pass or fail against thresholds.
4. "Can my index be cheaper?": `retrieval-lab optimize --plan --index-definition <index.json>`; list experiments with
   expected effect and risk. Ask before `--run --apply-to-dev`, which creates exp- indexes in a dev service only.
5. Recommend nightly runs, not per-PR gates (labels go stale on reindex).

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
