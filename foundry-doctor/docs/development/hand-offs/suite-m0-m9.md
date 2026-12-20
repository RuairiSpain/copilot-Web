# Foundry Doctor Suite hand-off (milestones M0 to M9)

Date: 2026-12-20. Branch: `feature/foundry-suite-v2`. Source: `docs/requirements/Foundry_Doctor_Suite_PRD.md` (v2.1).

## Delivered

- **M0** Catalogue suite fields on all 108 v1 rules; `rules/pack-definitions.yaml` and 26 generated pack files; public
  export `rules/export/catalog.json`; drift check (`rulecatalog generate-packs --check`, in `check-rule-catalog.sh`);
  `rules.packs` applied by every Doctor engine; config version 2; PSRule exporter moved (byte-identical output); ADR-030,
  ADR-031; ADRs consolidated in `docs/decisions/`.
- **M1-M3** Foundry Lint: `internal/source` (walker, .gitignore, globs, `--changed`), `internal/lint/detect` (seven
  detector kinds), inline suppressions, `lint`, `fix`, `packs`, `init`, `rules`; 89 Lint rules with positive and
  negative fixtures; network-free import test; redaction test; fingerprint stability test; preview-scan parity.
- **M5-M6** Foundry Insights: 26 KQL queries with a static check and exact-rendering verification in the Azure
  transport; per-run user hashing; k-anonymity; `probe`, `query`, `check`, `render`, `report`, `advise`; recorded
  healthy and unhealthy result sets.
- **M7** `retrieval-lab/` Python package (14 tests) and Doctor rule FND-RET-006.
- **M8** Seven Copilot skills, fallback script, structural and prompt checks, parity tests.
- **M9 (partial)** `docs/lint.md`, `docs/insights.md`, `docs/packs.md`, CHANGELOG, this hand-off, `foundry-suite-ci`
  workflow.

## Changed contracts

- Catalogue schema: `product`, `dataAccess`, `packs`, `detector`, `fixClass`, `previewSubject`, `relatedRules`; new input
  planes; phases `m0`..`m9`.
- Config schema: `version: 1 | 2`; `lint`, `insights`, `retrieval`, `capacity`; `rules.packs` pattern.
- Pack files: `pack-v2` (generated). New schemas: `insights-result.schema.json`, `retrieval-results.schema.json`.
- `pkg/sdk` is unchanged (RET-006 uses a provider, like the OPS rules).
- Azure transport: `QueryInsights` sends only verified catalogue renderings through the existing Log Analytics operation.

## Rule catalogue changes

269 rules: 156 Doctor, 89 Lint, 20 Insights, 4 Retrieval Lab. All pass `rulecatalog validate --phase0`.

## Tests executed and results

```
RESULT    GATE                               DETAIL
PASS      gofmt -l
PASS      git diff --check HEAD
PASS      go vet ./...
PASS      go test ./...
PASS      go test -race ./...
PASS      staticcheck ./...
SKIPPED   govulncheck ./...                  govulncheck not installed (scripts/install-dev-tools.sh)
PASS      go build ./cmd/foundry-doctor
PASS      check-rule-catalog.sh
PASS      check-no-secrets.sh
PASS      check-import-boundary.sh
PASS      bash -n scripts/ci/*.sh
PASS      harness unit tests
failed=0 skipped=1
```

Environment notes: proxy.golang.org and vuln.go.dev were blocked in the build sandbox. Go 1.26.9 was built from the
`go1.26.9` tag; dependencies came from their GitHub tags through a local file proxy, and `go.sum` verified every module
hash. staticcheck v0.6.1 (the pinned version) was built from source. govulncheck could not run without its database.

Also run: `retrieval-lab` pytest (14 passed); `copilot-skills/check_skills.py` (ok); preview-scan parity (12 passed);
`BenchmarkLint5000` 9.1 s on 2 vCPUs.

## Security and privacy review / Foundry lead review / Azure black belt review

Not run for this change. The independent reviews remain open, together with the deferred Go and security reviews of
ADR-019 (Suite PRD D-01).

## Known limitations

- Lint patterns are regular expressions (no AST); see the false-positive survey for measured precision.
- Insights telemetry attribute and column names, the workbook JSON shape and the ARM wrapper are [VERIFY]; no live
  workspace was queried. FIT-007 and ORP-001..004 skip (no gateway logs or inventory reader).
- Retrieval Lab does not query knowledge bases and has no `--foundry-evaluator`.
- `init` interactive mode only asks for a final yes/no.

## Definition of Done audit

| Item | Status | Evidence |
|---|---|---|
| M0 close v1 gates (D-01: live IDN-002/NET-002, SEC-005, Go and security reviews) | unmet | Not attempted; needs primary-source verification and live tests |
| M0 full verification rerun | met | Table above (govulncheck skipped) |
| M0 internal docs moved to docs/internal/ | unmet | Not done |
| M0 108 rules have the new fields; config v1 still passes; exporter byte-identical | met | catalogue tests; config tests; ADR-031 evidence |
| M1 parity, SARIF, benchmark, no network import | met except SARIF upload in a real repository | parity tests; `TestNoNetworkImports`; benchmark 9.1 s on 2 vCPUs |
| M2 redaction, false-positive budget, CI apply refusal | met | `TestSecretValuesNeverPrinted`; survey; `Fix` refuses `--apply --yes` with CI=true |
| M3 every rule has fixtures; [VERIFY] at info | met | `TestLintRuleFixtures`; catalogue notes |
| M4 new Doctor rules | partly met (7 of 48: RET-006, LCM-002/003/004, GW-007/008/011) | ADR-030 deviation 5; `internal/rules/lcm`, `internal/rules/gw` tests |
| M5 recorded tests, KQL check, k-anonymity, manager report | met | `internal/insights/...` tests |
| M6 advisors and cost formulas on recorded fixtures | met (no price table ships) | `TestAdvisors`, `TestCheckRecorded` |
| M7 metrics, no-content result, RET-006, apply-to-dev guard | met | retrieval-lab tests; `internal/rules/ret` |
| M8 structural and scripted prompt checks | met | `check_skills.py` |
| M9 release v0.2.0, signed artefacts, demo runbook | unmet | No release cut |

## Exact next-phase prerequisites

1. Run the foundry-lead, azure-black-belt, go-principal-engineer and security-reviewer reviews on this branch.
2. Verify the UNVERIFIED facts named in rule notes and raise severities to their targets.
3. Implement the remaining M4 Doctor rules. Each needs a verified response shape for its live read (recorded fixtures first).
4. Run `insights probe` against a real workspace and fix the attribute map.
