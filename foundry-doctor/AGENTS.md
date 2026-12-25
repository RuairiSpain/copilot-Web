# Agent Instructions

Tool-neutral summary for coding agents. `CLAUDE.md` has the full version.

## Objective

Implement Foundry Doctor, a Go rule platform that validates Microsoft Foundry
`azure.yaml`, Bicep, deployed Azure resources and selected runtime dependencies,
according to `docs/requirements/Foundry_Doctor_Implementation_PRD.md`.

## Workflow

1. Read `CLAUDE.md`, the active PRD phase, applicable ADRs and the latest hand-off.
2. Inspect the existing code before proposing changes.
3. Write a plan mapped to the phase Definition of Done.
4. Implement code, tests, documentation and samples.
5. Run `scripts/claude/verify-phase.sh`.
6. Obtain independent Foundry and Azure architecture reviews.
7. Resolve findings, then write the phase hand-off.

## Constraints

- Deterministic rules own all pass/fail decisions.
- Azure checks are read-only.
- Skipped does not mean passed.
- Do not parse Bicep by hand.
- Do not expose secrets or retrieved document content.
- Do not invent Azure or Foundry APIs, properties or limits.
- Do not mark a phase complete with unmet Definition of Done items.

## Foundry Doctor Suite (Suite PRD section 18)

1. Read section 0 of `docs/requirements/Foundry_Doctor_Suite_PRD.md`, then `CLAUDE.md`, the applicable ADRs and the
   newest hand-off.
2. Work one milestone at a time; map every acceptance criterion to code and tests before coding.
3. Add or change rules only through `rules/catalog/`. Regenerate packs, profiles, `docs/rule-catalog.md`,
   `rules/export/catalog.json` and the PSRule export; never hand-edit generated files.
4. A `[VERIFY]` fact without a primary source ships as `status: product-opinion` at `info`, or not at all; record the gap.
5. Respect data-access levels: Lint code must not import network clients; Insights queries must aggregate; Retrieval
   Lab result files must not contain content.
6. Never change Azure resources from Doctor, Lint or Insights. `fix` edits local files only with `--apply`.
   Retrieval Lab creates `exp-` indexes only with `--apply-to-dev`.
7. Keep business logic out of Cobra handlers; reuse the findings, fingerprint, suppression, baseline, report and
   exit-code packages.
8. Run `scripts/claude/verify-phase.sh` and the suite checks (`retrieval-lab` pytest, `copilot-skills/check_skills.py`,
   preview-scan parity) before declaring a milestone done.
9. Record any deviation as an ADR (ADR-030 onwards).
