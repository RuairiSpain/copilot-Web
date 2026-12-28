# Changelog

All notable Foundry Doctor changes are recorded here.

## Unreleased

### Foundry Doctor Suite (Suite PRD v2.1)

- Catalogue: 161 new rules (269 in total) across Doctor, Lint, Insights and Retrieval Lab; new fields `product`,
  `dataAccess`, `packs`, `detector`, `fixClass`, `previewSubject`, `relatedRules`; 26 packs with generated pack files
  and a public JSON export (ADR-030).
- `rules.packs` is applied: Doctor runs the Doctor rules of enabled packs; new packs are off by default, so existing
  projects see no change. Configuration version 2 adds `lint`, `insights`, `retrieval` and `capacity`.
- New commands: `lint`, `fix`, `packs`, `init`, `rules`, `insights probe|query|check|render|report|advise`;
  `assess waf --include <lint-report.json>`.
- Foundry Lint: repository-only engine with seven declarative detector kinds, inline suppressions, line-move-stable
  fingerprints and safe fixes. 89 Lint rules, each with positive and negative fixtures. 48 new Doctor rules ship as catalogue entries; seven are implemented (FND-RET-006, FND-LCM-002/003/004, FND-GW-007/008/011).
- Foundry Insights: 26 aggregate-only KQL queries that the Azure transport verifies before sending, per-run user
  hashing, k-anonymity, telemetry checks, four advisors, workbook/Grafana/KQL rendering and audience reports.
- New Doctor rule implementation FND-RET-006 (Retrieval Lab thresholds).
- Retrieval Lab (`retrieval-lab/`, Python) and seven GitHub Copilot skills (`copilot-skills/`) in the monorepo.
- PSRule exporter moved to `exporters/psrule/`; output stays in `foundry-rules/` (ADR-031).
- ADR-014 to ADR-017 moved from `docs/adr/` to `docs/decisions/`.

### Added

- deployment parameter files (`main.bicepparam`, `main.parameters.json` with azd `${VAR}` substitution from the selected environment) resolve parameter-driven
  conditions, regions, names and properties; literal Bicep defaults are applied only when a parameter file exists and are marked default-derived (ADR-018)
- module source files locate findings (`Location.File`) by compiled template hash; `Model.Variable`, `Model.TagsAreExpression`, `Model.FromDefault` for rules
- standalone `foundry-doctor version`
- `compare --fail-on-diff`
- azd extension entrypoint module under `extension/`
- strict v1 config schema documentation in `docs/configuration.md`
- local release rehearsal script and install scripts
- CSA demo runbook in `docs/demo/README.md`
- V1 product ADR addenda in `docs/adr/` (moved to `docs/decisions/` in the suite release)

### Changed

- repository configuration path is finalized as `.foundry-doctor/config.yaml`
- accepted policy keys now include:
  - `policy.network.dnsManagedByPolicy`
  - `policy.network.centralDns`
  - `policy.network.cloud`
  - `policy.environments.tiers`
  - `policy.preflight.deploymentHistoryMargin`
  - `policy.preflight.regionMatrixStalenessDays`
- Azure authentication now prefers `AZURE_ACCESS_TOKEN`, then `azd`, then `az`
- release workflow signs release archives and metadata with Sigstore keyless signing

### Compatibility

- minimum verified azd compatibility floor: `1.34.2`
- minimum verified Bicep compatibility floor: `0.48.1`
