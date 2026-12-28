# ADR-031: PSRule exporter location

Status: Accepted
Date: 2026-12-20
Decided by: the project owner (Suite PRD X-01, X-04)

## Context

`foundry-rules/tools/` held a maintainer generator that renders the catalogue as a PSRule rule set. The Suite PRD makes
foundry-rules an exporter of the catalogue rather than a product (D8) and leaves open where its output lives.

## Decision

1. The generator moves to `foundry-doctor/exporters/psrule/` (`generate.py`, `verify.py`, `rulespec.py`,
   `rulelogic.py`). It is unchanged apart from paths and the product filter below.
2. **Generated output stays in `foundry-rules/`** at the repository root. PSRule users keep the same path, baselines and
   `ps-rule.yaml`. `foundry-rules/README.md` points to the exporter and states that the folder is generated output.
3. Only `product: doctor` rules are exported. A Doctor rule added after the v1 decisions in `rulespec.py` becomes a
   `Foundry.NotEvaluated` placeholder (class needs-input for `dataAccess: source`, needs-live otherwise) until its PSRule
   logic is written.
4. The `foundry-rules` workflow also runs on catalogue and exporter changes, regenerates, and fails on drift (X-03).

## Evidence

The new generator, run on the migrated catalogue (with suite fields), produces output byte-identical to the old
generator run on the pre-migration catalogue (`diff -r`, 2026-12-20). The committed `foundry-rules/` output was stale
against catalogue edits made before this change; it was regenerated in the same commit.

## Consequences

- `foundry-rules/` can be removed later without touching the exporter; that would need a new ADR.
