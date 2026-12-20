# Foundry Doctor Suite — Umbrella Product Requirements Document

| | |
|---|---|
| Version | 2.1 (review fixes to 2.0; supersedes "Foundry Kit PRD" v1.0, 20 December 2026) |
| Date | 20 December 2026 |
| Owner | Ruairi O'Donnell |
| Audience | GitHub Copilot (implementer), maintainers, reviewers |
| Repository | `copilot-Web` monorepo: `foundry-doctor/`, `foundry-rules/`, new `retrieval-lab/` and `copilot-skills/` |
| Status | Ready for implementation, starting at milestone M0 |

### Changes in 2.1

| # | Change | Sections |
|---|---|---|
| C1 | Added Doctor packs `foundry-identity-live` and `foundry-delivery-live` so every Doctor rule belongs to a Doctor pack | 6.1, 9.x headers |
| C2 | Packs are single-product; moved FND-NET-020, FND-FIT-007, FND-IQ-020, FND-RET-006, FND-OPS-007/008 to packs of their own product | 6.1, 8.1, 9.x |
| C3 | Defined `previewSubject`; rules that detect preview use are not capped | 8.1, 9.1, 9.2 |
| C4 | Insights user hashing uses a per-run key so the long-term salt never appears in query text or query audit logs | 6.2, 7.5, 13.3 |
| C5 | Named the network-free package set for the Lint import test | 10.3 L-01, 15 |
| C6 | Lint fingerprint adds an occurrence index for identical matches | 10.3 L-04 |
| C7 | Insights may read L0 (config, Lint and Doctor report files) | 4.2, 10.4 I-01 |
| C8 | One ADR folder; FND-SEC-005 status; FND-IQ-016 moved to Lint; Doctor's L0 scope clarified | 0, 4.3, 9.3, 9.8 |

---

## 0. How to use this document

**For GitHub Copilot:** this PRD defines the *product line*, the boundaries between products, the new rule groups and the build order. It does **not** replace the existing Foundry Doctor documents. Read in this order:

1. This PRD (product line, boundaries, new scope, milestones).
2. `foundry-doctor/CLAUDE.md` and `foundry-doctor/AGENTS.md` (engineering rules, which still apply to every product in the suite).
3. `foundry-doctor/docs/requirements/Foundry_Doctor_Implementation_PRD.md` (authoritative for the existing doctor commands and internals).
4. `foundry-doctor/docs/decisions/` (ADRs; add new ADRs there as ADR-030 onwards).
5. `foundry-doctor/docs/rule-catalog.md` and `rules/catalog/` (the rule catalogue).

**Conflict rule:** if this PRD and the existing doctor PRD disagree about an existing doctor command, the doctor PRD wins and the conflict is recorded as an ADR. If they disagree about anything new (Lint, Insights, Retrieval Lab, Copilot Skills, packs, new rule groups), this PRD wins.

**Marker:** `[VERIFY]` means a fact that must be read from a primary source (Microsoft Learn, an Azure REST spec or SDK source) before it is implemented. The existing doctor rule applies: *do not implement a property name, API version, limit or role requirement without a verified primary source.*

---

## 1. Summary

The repository holds two overlapping projects and a third plan:

- **foundry-doctor**: a mature Go CLI and azd extension that validates Foundry projects deployed with azd (`azure.yaml`, compiled Bicep/ARM, environments, deployment preflight, runtime health). It has 108 rules, signed releases and strong safety contracts.
- **foundry-rules**: the same 108 rules re-expressed as a PSRule rule set; only 28 rules are evaluated.
- **Foundry Kit PRD (v1)**: a plan for a new Python engine covering application code, agents, prompts, telemetry, retrieval quality and operations.

This PRD merges them into **one suite of six products** that share one rule catalogue, one findings format and one adoption model (profiles, baselines, suppressions, SARIF, exit codes). Each product has a single job and a declared data-access level, so a team can adopt only what it needs.

| # | Product | One-line job | Engine |
|---|---|---|---|
| 1 | **Foundry Rules** (catalogue) | Define what "good" looks like, once | YAML data in `foundry-doctor/rules/` |
| 2 | **Foundry Doctor** | Is my infrastructure valid, deployable and healthy? | Existing Go binary |
| 3 | **Foundry Lint** | Will my code, agents, prompts and pipelines behave in production? | New commands in the same Go binary |
| 4 | **Foundry Insights** | What does production cost, how fast is it, and where is it slow? | New commands in the same Go binary |
| 5 | **Foundry Retrieval Lab** | Is search returning the right documents, and can the index be cheaper or faster? | New Python package |
| 6 | **Foundry Copilot Skills** | Use all of the above from GitHub Copilot in plain language | GitHub Copilot skills (thin wrappers) |

`foundry-rules` stops being a product and becomes the **PSRule exporter** of the catalogue.

---

## 2. Decision record (what changed from the Foundry Kit PRD v1)

| # | Decision | Reason |
|---|---|---|
| D1 | **One Go binary** (`foundry-doctor`) hosts Doctor, Lint and Insights. No new Python engine. | Doctor already has the engine, findings model, fingerprints, baselines, suppressions, SARIF, exit codes, signed releases and an azd extension. Rebuilding that in Python doubles maintenance. |
| D2 | **Retrieval Lab is a separate Python package.** | It must read documents and queries. Doctor promises never to read document content; that promise must stay true for the binary. Python also has the evaluation SDKs. |
| D3 | **Rule IDs use the doctor format `FND-<GROUP>-<NNN>`.** Kit IDs (FPS-001, ISO-003, …) are retired; section 9 maps every one. | One catalogue, one ID space. |
| D4 | **Profiles are `dev`, `test`, `prod`** (doctor's names). The Kit's `stage` maps to `test`. | Existing profiles, baselines and configuration use these names. |
| D5 | **One configuration file: `.foundry-doctor/config.yaml`.** The Kit's `.foundry-kit.yaml` is not created. New sections are added to the existing strict schema. | One file to learn; existing schema validation applies. |
| D6 | **Products are bounded by data-access level** (section 4), not by Azure service. | This is what a security reviewer asks first, and it lets each product make a simple promise. |
| D7 | **Packs are the unit of choice.** Developers enable packs in config; products only run enabled packs. | "Pick the features you want." |
| D8 | **`foundry-rules` becomes an exporter** at `foundry-doctor/exporters/psrule/`, regenerated in CI, labelled "partial". | Avoids a second source of truth while still serving PSRule users. |
| D9 | **Close the doctor v1 gates before new scope ships** (milestone M0). | Live checks for FND-IDN-002 and FND-NET-002, FND-SEC-005, deferred Go and security reviews, full verification rerun. |
| D10 | **Local file edits (`fix`) are allowed; Azure changes are not.** `fix` writes a patch by default and only edits files with `--apply`. Insights never deploys dashboards; it renders files and prints commands. | Keeps the read-only promise for Azure; matches `annotate`, which never edits originals. |
| D11 | **Grouping is by topic; the `product` field says which engine evaluates a rule.** A group (for example SEC) can contain both Doctor and Lint rules. | Keeps familiar group names and avoids parallel groups such as "SEC" and "LINT-SEC". |

---

## 3. Current state (input to this PRD)

### 3.1 foundry-doctor (keep, extend)

| Area | Facts from the repository |
|---|---|
| Language and size | Go 1.26.9, Cobra, `go.yaml.in/yaml/v3`. About 54,600 lines of Go and 44,200 lines of tests. |
| Commands | `doctor`, `explain`, `compare`, `version`, `preflight`, `runtime`, `assess waf`, `graph`, `annotate`, `cost`. `scaffold` and `--export-tool-config` are planned, not built. |
| Delivery | Standalone binary and `azd foundry …` extension. Windows and Linux, amd64 and arm64. Signed releases (Sigstore), SBOM, provenance, install scripts. |
| Catalogue | 108 rules in `rules/catalog/<group>/FND-*.yaml`: CFG 12, COST 4, DEP 12, ENV 4, GW 6, IDN 6, IQ 12, NET 11, OPS 10, REL 9, RUN 8, SEC 14. Fields: `id, version, group, title, description, status, phases, inputs, basis, category, pillar, severity{dev,test,prod}, compatibility, evidence, recommendation, fix, sources[{url,lastVerified,verifiedVia,note}], overlap, implementation{owner,package}, testability, tests{positive,negative,skipped,uncertain}, notes`. |
| Packs and profiles | `rules/packs/foundry-core.yaml` (pack-v1), generated `rules/profiles/foundry-{dev,test,prod}.yaml`. |
| Engine contract | `pkg/sdk`: `Rule` interface (`ID()`, `Evaluate(ctx, *Input) (Result, error)`), `Input` with `ARMModel`, `AzureYAMLView`, `Policy`. Findings carry `ruleId, ruleVersion, severity, category, pillar, basis, profile, resource, location, evidence, recommendation, fix, docsUrl, lastVerified, confidence, suppressed, baselined, fingerprint, adapter, key`. Fingerprint v3 = hash of rule ID, rule version, resource type/name/ID, file and key (line numbers excluded). |
| Outcomes | pass, fail, skipped, uncertain. Skipped is never passed. Exit codes: 4 internal, 2 could not run, 3 strict skip, 1 findings at or above `--fail-on`, 0 clean. |
| Config | `.foundry-doctor/config.yaml`, strict schema `schemas/config.schema.json` with top-level keys `version, profile, inputs, rules{include,exclude,packs}, validation{bicep,azure,runtime}, policy, adoption{baseline,suppressions}, outputs{formats,directory}, advanced{psrule,checkov,bicep,adapters}, environments`. |
| Safety | Read-only Azure access. Probe classes `safe-local`, `control-plane`, `data-plane` (metadata only), `vnet-only`. Never emits secrets, prompts or document content. Redirects disabled; host names validated. Optional LLM explanation is advisory only and never changes findings. |
| Not delivered (v1 gates) | Live parts of FND-IDN-002 and FND-NET-002; FND-SEC-005 (ADR-022, ADR-023, ADR-028). Whole-codebase Go and security reviews deferred (ADR-019). Final full verification rerun blocked by a workspace hook (v1 audit). Overlap research largely "unresearched" or provisional. |
| Gaps against the Kit plan | No application-code, prompt, agent, skill, dataset or pipeline scanning; Terraform not compiled; no telemetry, dashboards, retrieval evaluation, model lifecycle, hosted-agent sizing or session advice. |

### 3.2 foundry-rules (convert to exporter)

- PSRule rule set generated from the doctor catalogue by `tools/generate.py`, `rulespec.py`, `rulelogic.py`; checked by `verify.py` and `tests/Invoke-FixtureCheck.ps1`.
- 100 YAML rules (20 evaluated, 80 `Foundry.NotEvaluated` placeholders) and 8 PowerShell rules: **28 of 108 evaluated**.
- Baselines `Foundry.Dev`, `Foundry.Test`, `Foundry.Prod`. CI fixture check passed on 2026-10-17 for 10 hand-written fixtures. Bicep input, `.bicepparam`, baseline application and several PSRule behaviours are unverified.

### 3.3 foundry-preview-scan (port into Lint)

Standalone GitHub Copilot skill with a Python scanner (`scripts/scan_preview_usage.py`) that finds preview API versions, `Foundry-Features` preview headers and pre-release SDKs, with file and line. It becomes the first Lint pack (`lint-preview`, group PRV) and keeps its script as a no-install fallback.

---

## 4. Product boundaries

### 4.1 Data-access levels

Every rule, probe and query declares exactly one level. A product may only use the levels listed for it. CI enforces this (section 15).

| Level | Name | What may be read | Example |
|---|---|---|---|
| L0 | `source` | Files in the repository: code, IaC, config, prompts, skills, pipelines, datasets the team owns as test data | Lint, Doctor `--local` |
| L1 | `control-plane` | Azure Resource Manager metadata (GET and sanctioned read POSTs) | Doctor `preflight` |
| L2 | `data-plane-metadata` | Service metadata only: index definitions, knowledge sources, agent and toolbox definitions, session lists. Never document bodies, prompts, completions or tool outputs | Doctor `runtime`, `--iq-metadata` |
| L3 | `telemetry-aggregate` | Aggregated query results from Log Analytics / Application Insights / Cost Management: counts, percentiles, sums. User identifiers only as salted hashes; groups below the k-anonymity threshold are suppressed | Insights |
| L4 | `content` | Document text, query text, search results, prompts and completions | Retrieval Lab only, opt-in |

### 4.2 Product contracts

| Product | Levels | Promise to the user | Writes |
|---|---|---|---|
| Foundry Rules | none | The catalogue is data; it runs nothing | — |
| Foundry Doctor | L0, L1, L2 | "Reads source and Azure metadata. Never changes Azure. Never reads content." | Reports; `annotate` review copies |
| Foundry Lint | L0 | "Reads only your repository. No network. No credentials." | Reports; patches; files only with `fix --apply` |
| Foundry Insights | L3 (plus L1 to discover resources, L0 for config and Lint/Doctor report files) | "Reads aggregates only. Users are hashed. Small groups are hidden. Deploys nothing." | Reports, dashboard files, KQL files |
| Foundry Retrieval Lab | L0, L2, L4 | "Reads your golden set and search results to measure quality. Keeps results local. Creates experiment indexes only when you ask, only with an `exp-` prefix, only in a service you mark as dev." | Result files; optional experiment indexes |
| Foundry Copilot Skills | as the product called | "Calls the products above; never sends credentials or content to the chat beyond what you ask." | none |

### 4.3 What each product is NOT for

| Product | Not for |
|---|---|
| Doctor | Application code analysis, prompts, telemetry, retrieval quality. Doctor may read repository files that describe infrastructure (IaC, index and skillset JSON, `lifecycle.yaml`) and check that a file exists (for example a runbook); anything that inspects application code is a Lint rule |
| Lint | Anything needing Azure access (it reports "needs Doctor" instead) |
| Insights | Pass/fail infrastructure validation; reading prompts or completions |
| Retrieval Lab | Infrastructure validation; production monitoring |
| Copilot Skills | Holding rules or logic of their own |

---

## 5. Personas and product fit

| Persona | Main question | Products | Typical command |
|---|---|---|---|
| Foundry developer | "Will my change break, leak or cost too much?" | Lint, Doctor (local), Skills | `foundry-doctor lint --changed` |
| Platform engineer | "Is every environment built to our standard?" | Doctor, Rules, Lint (IaC and pipeline packs) | `foundry-doctor doctor --profile prod` |
| Security architect | "Can users see each other's data? Is egress controlled?" | Doctor, Lint (ISO, MEM, SEC), `assess waf` evidence pack | `foundry-doctor assess waf --evidence-pack` |
| Search / RAG engineer | "Is retrieval good, and can the index be cheaper?" | Retrieval Lab, Doctor (IQ) | `retrieval-lab run`, `retrieval-lab optimize` |
| SRE / operations | "Where is the latency? Are sessions sized right?" | Insights | `foundry-doctor insights advise sizing` |
| FinOps / budget owner | "What does each model, agent, team and user cost?" | Insights | `foundry-doctor insights report --audience finops` |
| Product / engineering manager | "Are we ready for production? What are the top risks?" | Doctor `assess waf`, Insights report | `foundry-doctor insights report --audience manager` |
| Support engineer | "Why is this agent failing?" | Doctor `runtime`, Insights traces | `foundry-doctor runtime` |

---

## 6. Pick-what-you-want model

### 6.1 Packs

A pack is a named list of rule IDs (existing `pack-v1` schema, extended with `product`, `defaultEnabled` and `detects`). Products only evaluate rules in enabled packs. A rule may be in several packs.

| Pack ID | Product | Groups | Default | Auto-suggested when `init` detects |
|---|---|---|---|---|
| `foundry-core` | Doctor | existing phase-1 offline rules | on | `azure.yaml` with `azure.ai.*` hosts |
| `foundry-preflight` | Doctor | DEP | on for `preflight` | always |
| `foundry-runtime` | Doctor | RUN | on for `runtime` | always |
| `foundry-iq` | Doctor | IQ (Doctor rules), RET-006 | off | Search resources, knowledge base connections |
| `foundry-gateway` | Doctor | GW, gateway parts of COST/REL | off | `Microsoft.ApiManagement/*` resources |
| `foundry-lifecycle` | Doctor | LCM (IaC and live) | off | model deployments |
| `foundry-isolation-live` | Doctor | ISO, MEM and NET egress live rules | off | hosted agents or memory stores |
| `foundry-identity-live` | Doctor | IDN-011/013/014, SEC-017, AGT-013, PUB-001 | off | toolboxes, connectors, Key Vault or Teams/M365 publishing |
| `foundry-delivery-live` | Doctor | PIPE-006/009, AGT-008, HOST-011, OPS-012/013/016/017 | off | agent versions or hosted agents in `test`/`prod` |
| `lint-preview` | Lint | PRV | on | any Foundry SDK or REST use |
| `lint-security` | Lint | SEC, IDN (code rules) | on | always |
| `lint-app` | Lint | APP | on | any model or agent SDK use |
| `lint-agents` | Lint | AGT | off | prompt agents, toolboxes, MCP, skills |
| `lint-memory` | Lint | MEM (code rules) | off | memory SDK calls |
| `lint-isolation` | Lint | ISO, HOST (code rules) | off | hosted agents, session or file APIs |
| `lint-lifecycle` | Lint | LCM (code rules) | off | model names in code |
| `lint-fit` | Lint | FIT (Lint rules) | off | chat completions or responses calls |
| `lint-publish` | Lint | PUB | off | Teams/M365 publishing config |
| `lint-pipeline` | Lint | PIPE (Lint rules), EVL-001, OPS-007/008 | off | `.github/workflows`, `azure-pipelines.yml` |
| `lint-observability` | Lint | OPS (code rules), NET-020 | off | any app code |
| `lint-retrieval` | Lint | RET-001/005, IQ (Lint rules) | off | Search or knowledge base clients |
| `insights-core` | Insights | KQL catalogue, report, FIT-007, IQ-020 | off | `insights.workspaceId` set |
| `insights-hosted` | Insights | HOST (telemetry rules), session advisors | off | hosted agents |
| `insights-traces` | Insights | TRC | off | OpenTelemetry tracing present |
| `insights-hygiene` | Insights | ORP | off | always (when enabled) |
| `retrieval-lab` | Retrieval Lab | RET-002/003/004/007 | off | golden set folder exists |

A pack holds rules of its own `product` only. `cmd/rulecatalog` fails when a rule lists a pack of another product, and when a rule with `status` other than `deprecated` is in no pack. FND-OPS-007 and FND-OPS-008 leave `foundry-core` when they move to Lint; the regenerated `foundry-core` pack and profiles record this.

### 6.2 Configuration (additions to `.foundry-doctor/config.yaml`)

The schema stays strict. Bump `version` to `2`. A `version: 1` file keeps working unchanged (all new sections optional, new packs off unless listed).

```yaml
version: 2
profile: test                         # dev | test | prod (unchanged)

rules:
  packs: [foundry-core, foundry-iq, lint-preview, lint-security, lint-app, lint-agents, lint-isolation]
  include: []                         # unchanged: extra rule IDs or globs
  exclude: [FND-FIT-*]                # unchanged

lint:                                 # NEW — Foundry Lint
  paths: [src, infra, agents, .github]
  exclude: ["**/node_modules/**", "**/.venv/**", "**/dist/**", "**/*.min.js"]
  languages: [python, csharp, typescript, javascript, java, go]
  prompts: ["agents/**/*.md", "**/*.prompty", "prompts/**"]
  datasets: ["eval/**/*.jsonl", "golden/**/*.jsonl"]
  maxFileBytes: 1048576
  inlineSuppressions: true            # allow `foundry-doctor: ignore …` comments

insights:                             # NEW — Foundry Insights
  workspaceId: <log-analytics-workspace-guid>
  appInsights: [<resource-id>]
  costExport: null                    # optional Cost Management export location
  timeRange: P7D
  userHash:
    saltEnv: FOUNDRY_INSIGHTS_SALT    # salt read from env, never stored, never sent in a query
  kAnonymity: 5                       # hide groups with fewer distinct users
  prices: .foundry-doctor/prices.yaml # optional override of token and compute prices
  attributes: default                 # name of OpenTelemetry attribute map (see 11.3)

retrieval:                            # NEW — read by Doctor for RET rules and by Retrieval Lab
  goldenSet: golden/qrels.jsonl
  thresholds: golden/thresholds.yaml
  results: .foundry-doctor/retrieval/latest.json

capacity:                             # NEW — used by HOST, PIPE, Insights advisors
  expectedUsers: 2000
  peakConcurrentSessions: 150
  channel: teams                      # web | teams | m365 | api | isv-gateway

adoption:                             # unchanged
  baseline: .foundry-doctor/baseline.json
  suppressions: .foundry-doctor/suppressions.yaml
```

### 6.3 Choosing products

- **Lint only:** install the binary, run `foundry-doctor lint`. No Azure sign-in.
- **Doctor only:** unchanged from today.
- **Insights only:** set `insights.workspaceId`, sign in, run `foundry-doctor insights …`.
- **Retrieval Lab only:** `pip install foundry-retrieval-lab`; it does not need the Go binary (it can optionally write a result file that Doctor's RET rules read).
- **Skills only for some areas:** each Copilot skill installs separately (section 10.6).

---

## 7. Architecture

```
                         rules/catalog  (Foundry Rules, YAML)
                                │  generated
          ┌─────────────────────┼───────────────────────────────┐
          ▼                     ▼                               ▼
   rules/packs, profiles   exporters/psrule (PSRule)     docs/rule-catalog.md
          │
          ▼
  foundry-doctor binary (Go) ─────────────────────────────────────────────
  │ shared: config, selector, findings, fingerprint, baseline, suppressions,
  │         report (console/json/markdown/sarif/html), explain, exit codes
  │
  ├─ Doctor   : doctor | preflight | runtime | compare | graph | annotate | cost | assess waf
  ├─ Lint     : lint | fix | packs | init            (L0 only, no network)
  └─ Insights : insights probe | query | render | report | advise   (L3)
          ▲
          │ reads result file (metrics only)
  retrieval-lab (Python)  : init | validate | run | compare | optimize     (L0, L2, L4)
          ▲
  copilot-skills/*  (GitHub Copilot skills calling the commands above)
```

### 7.1 Engine extensions (Go)

| Package | New or changed | Purpose |
|---|---|---|
| `pkg/sdk` | changed (additive) | Add `SourceView` to `Input`; add `Product`, `Pack`, `DataAccess` to `Finding` and rule metadata; add `TelemetryView` for Insights rules. |
| `internal/source` | new | Repository walker: honours `.gitignore`, `lint.paths/exclude`, size limit, binary detection; language detection by extension and shebang; `--changed` via `git diff --name-only <base>`. |
| `internal/lint/detect` | new | Detector kinds (7.2). |
| `internal/lint/suppress` | new | Inline suppression comments; feeds the existing suppression model (reason and expiry required). |
| `internal/fix` | new | Patch generation and safe application (7.4). |
| `internal/rules/<group>` | new groups | PRV, LCM, AGT, MEM, ISO, HOST, FIT, PUB, APP, PIPE, EVL, RET, TRC, ORP; new rules in existing groups. |
| `internal/insights/query` | new | Log Analytics query client (L3), result shaping, hashing, k-anonymity. |
| `internal/insights/kql` | new | Embedded KQL catalogue with headers and attribute map. |
| `internal/insights/render` | new | Azure Workbook JSON, Grafana JSON, KQL files, Markdown/HTML reports. |
| `internal/insights/advise` | new | Sizing, session-timeout, multiplexing and BFF advisors. |
| `exporters/psrule` | moved | The former `foundry-rules/tools` generator, run in CI. |

### 7.2 Lint detector kinds

| Kind | Inputs | How it works | Confidence default |
|---|---|---|---|
| `regex` | any text file | Line-oriented patterns with optional "near" context (N lines) and negative patterns. | `possible` |
| `call` | code files | Language-aware token scan for a call or constructor name and its literal arguments (no full AST in v1). Handles Python, C#, TS/JS, Java, Go. | `likely` |
| `structured` | YAML, JSON, `.bicepparam` text, Dockerfile, workflow YAML | Path queries on parsed documents with line mapping (reuse doctor's YAML line tracking). | `likely` |
| `manifest` | `requirements.txt`, `pyproject.toml`, `package.json`, `*.csproj`, `pom.xml`, `go.mod` | Dependency name and version extraction; pre-release detection. | `likely` |
| `prompt` | prompt and instruction files, SKILL.md | Section and token heuristics (length, dynamic content near the start, missing sections). Token count by a documented approximation (characters ÷ 4) unless a tokenizer is configured. | `possible` |
| `dataset` | `.jsonl`, `.csv` | Schema, counts, duplicates, label distribution. Never prints row content, only row numbers and counts. | `likely` |
| `presence` | repository | A required file or folder exists or not (runbook, golden set, pipeline). | `likely` |

A future `ast` kind (tree-sitter) is out of scope for v1; record it as an ADR if regex/call detectors prove too noisy (false-positive budget in section 16).

### 7.3 Outcomes for Lint

Lint uses the doctor outcomes. A Lint rule that needs Azure evidence to decide reports **skipped** with `missingCapability: doctor-live` and names the Doctor rule that covers it. It never guesses a pass.

### 7.4 `fix`

- `foundry-doctor fix [--rules <selector>] [--out fix.patch]` writes a unified diff. Default: patch only.
- `--apply` applies the patch to local files after showing it; `--yes` skips the prompt and is refused when `CI=true` unless `--allow-ci-apply` is also set.
- Each fix is classified in the catalogue: `safe` (mechanical, behaviour-preserving for the property), `suggested` (needs review), `none`.
- `fix` never touches files outside the repository, never edits generated ARM JSON, and refuses when the working tree has uncommitted changes to the target files unless `--force`.

### 7.5 Insights query path

- Authentication: same chain as doctor (`AZURE_ACCESS_TOKEN`, then `azd auth token`, then `az account get-access-token`), requesting the Log Analytics audience `[VERIFY: https://api.loganalytics.io]`. Never reuses a token across audiences (same rule as `docs/llm.md`).
- Endpoint: Log Analytics query API `[VERIFY: current endpoint and api-version]`; host suffix allow-list and redirects disabled, as in `internal/runtime/http.go`.
- Every KQL file must aggregate. A static check rejects queries that project raw `customDimensions` message content fields or return more than `maxRows` (default 5,000).
- User identifiers are hashed in KQL before leaving the workspace, with a **per-run key**, not the salt: `runKey = HMAC-SHA256(salt, workspaceId + timeRange + reportId)`, computed locally; the query uses `hash_sha256(strcat(runKey, user_id))`. Query text is recorded in `LAQueryLogs`, so the long-term salt must never appear in it. A leaked run key only links hashes inside that one run.
- Consequence: hashed IDs are stable within one report, not across reports. Trends over time use counts and percentiles, never per-hashed-user series. Groups with fewer than `kAnonymity` distinct users are collapsed into "other".
- A static check rejects any query parameter or KQL file that contains the value of `saltEnv`.

---

## 8. Catalogue changes

### 8.1 New catalogue fields (additive; bump catalogue schema minor version)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `product` | `doctor` \| `lint` \| `insights` \| `retrieval-lab` | yes | Which product evaluates the rule. |
| `dataAccess` | `source` \| `control-plane` \| `data-plane-metadata` \| `telemetry-aggregate` \| `content` | yes | Highest level the rule reads (section 4.1). Must be allowed for `product`. |
| `packs` | list of pack IDs | yes | Packs that include the rule (generated packs files are checked against this). |
| `detector` | object | Lint only | `kind` (7.2), `languages`, `patterns`, `paths`, `near`, `negative`. Patterns live in the catalogue so they are reviewable and exportable. |
| `fixClass` | `safe` \| `suggested` \| `none` | yes | Used by `fix`. |
| `previewSubject` | bool | yes | `true` when the rule checks how a preview feature is configured or used well (for example FND-FIT-003, FND-MEM-007, FND-NET-018). Severity is capped at `warning` in every profile unless `basis` contains `platform` (a platform-basis rule stays `error`, as today). `false` when the risk the rule detects *is* the use of a preview feature (FND-PRV-001..007, FND-LCM-004); those keep their listed severities. |
| `relatedRules` | list of IDs | no | Cross-product links, for example a Lint rule and the Doctor live rule for the same risk. `explain` prints them. |

Existing fields (`inputs`) gain new values: `source-code`, `prompt`, `skill`, `pipeline`, `dataset`, `dockerfile`, `telemetry`, `retrieval-results`.

### 8.2 Catalogue rules that do not change

All existing rule-quality rules in `CLAUDE.md` apply to new rules: stable ID, version, rationale, per-profile severity, evidence definition, remediation, docs URL, `lastVerified`, compatibility, and positive, negative and skipped tests. Product-opinion rules are labelled `status: product-opinion`.

### 8.3 New groups

| Group | Topic | Main product |
|---|---|---|
| PRV | Preview feature usage | Lint (one live rule in Doctor) |
| LCM | Model lifecycle and deprecation | Lint and Doctor |
| AGT | Agent configuration: prompts, instructions, toolbox, MCP, skills, connectors | Lint (some Doctor live) |
| MEM | Memory | Lint and Doctor |
| ISO | Session, file and artifact isolation | Lint and Doctor |
| HOST | Hosted agent sizing, timeouts, sessions | Lint and Insights |
| FIT | Model fit, routing and caching | Lint and Insights |
| PUB | Teams / Microsoft 365 publishing | Lint and Doctor |
| APP | Application code resilience and hygiene | Lint |
| PIPE | Delivery pipeline and release practice | Lint and Doctor |
| EVL | Evaluation datasets | Lint |
| RET | Retrieval quality | Lint and Retrieval Lab |
| TRC | Trace anti-patterns | Insights |
| ORP | Orphaned and unused resources | Insights |

---

## 9. Rule mapping: Foundry Kit v1 IDs to catalogue IDs

Status: **exists** = already in the doctor catalogue (no new rule; extend description/evidence if noted), **extend** = existing rule gains the Kit scope (bump its version), **new** = new catalogue entry. Severity is `dev/test/prod` (I = info, W = warning, E = error). Every new rule ships with positive, negative and skipped fixtures.

### 9.1 Preview (PRV) — pack `lint-preview`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| FPS-001 | FND-PRV-001 | lint | new | `api-version` containing `preview` on a Foundry project-endpoint call (classify scope: project endpoint, account, ARM, external, unknown; only project-endpoint calls are blocked by "disable preview features") | W/E/E |
| FPS-002 | FND-PRV-002 | lint | new | `Foundry-Features` header value ending in `Preview` (case-insensitive) | W/E/E |
| FPS-003 | FND-PRV-003 | lint | new | Bare `YYYY-MM-DD-preview` literal | I/W/W |
| FPS-004 | FND-PRV-004 | lint | new | `Foundry-Features` header set from a variable | I/W/W |
| FPS-005 | FND-PRV-005 | lint | new | Pre-release Foundry SDK dependency | I/W/W |
| FPS-006 | FND-PRV-006 | doctor | new | Live: preview features allowed on a project whose environment is `test` or `prod` `[VERIFY property]` | I/W/W |
| PROD-009 | FND-PRV-007 | lint | new | Preview evaluation GitHub Action used in a repository whose target project disables preview features | W/W/W |
| EXP-002 | — | — | dropped | Covered by PRV-001..006 inventory output | — |

All PRV rules set `previewSubject: false`. Facts to encode: blocked calls return HTTP 403 `PreviewFeaturesDisabled`; the setting does not cover ARM, account-level endpoints, Azure Policy, preview metrics or AI Search.

### 9.2 Model lifecycle (LCM) — packs `lint-lifecycle`, `foundry-lifecycle`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| LIFE-001 | FND-LCM-001 | lint | new | Model name or version hard-coded in application code instead of configuration | I/W/W |
| LIFE-002 | FND-LCM-002 | doctor | new | Deployment `versionUpgradeOption: NoAutoUpgrade` with no upgrade runbook (`docs/runbooks/model-upgrade*.md`) | I/W/E |
| LIFE-003 | FND-LCM-003 | doctor | new | Provisioned deployment with no replacement plan | I/W/E |
| LIFE-004 | FND-LCM-004 | doctor | new | Preview model version in a `prod` deployment | W/E/E |
| LIFE-005 | FND-LCM-005 | lint | new | No regression evaluation set for the deployed model | I/W/E |
| LIFE-006 | FND-LCM-006 | lint | new | Fine-tuned model with no tracked retirement date (`.foundry-doctor/lifecycle.yaml`) | I/W/W |
| LIFE-007, EXP-001 | FND-LCM-007 | doctor | new | Live: deployed model version retiring within 90 days (W) or 30 days (E) | W/E/E |
| LIFE-008 | FND-LCM-008 | doctor | new | Live: deployment on a model in Legacy or Deprecated status | W/E/E |
| LIFE-009 | FND-LCM-009 | doctor | new | Live: replacement model available in region but no evaluation referencing it in 30 days (reads evaluation metadata only) | I/W/W |

FND-LCM-004 sets `previewSubject: false`. Related existing rule: FND-CFG-010 (model versions pinned). Live source: models list by location `[VERIFY api-version]`, fields `lifecycleStatus`, `deprecation.inference`, `deprecation.fineTune`. Output extra: a migration checklist per affected deployment.

### 9.3 Foundry IQ / AI Search (IQ) — packs `foundry-iq` (Doctor rules), `lint-retrieval` (Lint rules), `insights-core` (IQ-020)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| SRCH-001 | FND-IQ-013 | doctor | new | Vector field without scalar or binary quantization | I/W/W |
| SRCH-002 | FND-IQ-014 | doctor | new | Binary quantization on fields under 1,024 dimensions | W/W/W |
| SRCH-003 | FND-IQ-015 | doctor | new | `text-embedding-3-*` without MRL truncation where storage matters (advice) | I/I/I |
| SRCH-004 | FND-IQ-016 | lint | new | `stored: false` vectors with partial document updates (merge) in code | W/E/E |
| SRCH-005 | FND-IQ-017 | doctor | new | Vector fields `retrievable: true` when the app never returns vectors | I/W/W |
| SRCH-006 | FND-IQ-018 | doctor | new | float32 where `Collection(Edm.Half)` would do (advice) | I/I/I |
| SRCH-007 | FND-IQ-019 | lint | new | Vector-only queries with no semantic ranker; recommend hybrid + semantic unless golden-set evidence (RET) shows no loss | I/W/W |
| SRCH-008 | FND-IQ-012 | doctor | extend | Semantic configuration missing when semantic ranking is expected | as existing |
| SRCH-009 | FND-IQ-020 | insights | new | HNSW parameters at defaults while search p95 latency is high | I/I/W |
| SRCH-010 | FND-IQ-021 | doctor | new | Indexer with no schedule or slower than `policy.freshness` | I/W/W |
| KB-001 | FND-IQ-022 | lint | new | App queries several indexes separately; suggest one knowledge base with several sources | I/I/I |
| KB-002 | FND-IQ-023 | doctor | new | Knowledge base retrieval reasoning effort not set explicitly (`auto` is preview) | I/W/W |
| KB-003 | FND-IQ-024 | doctor | new | Knowledge sources without descriptions or retrieval instructions (hurts source routing) | W/W/W |
| KB-004 | FND-IQ-009 | doctor | exists | Document-level access control configured when required | as existing |
| KB-005 | FND-IQ-025 | lint | new | Remote knowledge source used where citation URLs are required (preview sources return none) | I/W/W |
| KB-006 | FND-IQ-007 | doctor | exists | Knowledge source type/API and planning model supported | as existing |
| SKL-001 | FND-IQ-026 | lint | new | Custom chunking/embedding code where built-in skills or integrated vectorization would do | I/I/I |
| SKL-002 | FND-IQ-027 | doctor | new | Custom Web API skill without auth, timeout, batch size or retry settings | W/W/E |

FND-IQ-016 is a Lint rule because it inspects application code; it reads the committed index JSON and the code (both L0). Offline evidence for IQ-013..015, 017, 018, 021, 023, 024, 027 comes from index, skillset and knowledge-source JSON committed in the repository (L0) or, with `--iq-metadata`, from the Search data plane (L2, metadata only, ADR-028 rules apply).

### 9.4 Model fit, routing and caching (FIT) — packs `lint-fit`, `insights-core` (FIT-007)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| FIT-001 | FND-FIT-001 | lint | new | Classification, yes/no or scoring prompts sent to a large chat model; suggest `Microsoft-Decision-1.1` | I/I/I |
| FIT-002 | FND-FIT-002 | lint | new | Hand-coded model switching; suggest model router | I/I/I |
| FIT-003 | FND-FIT-003 | lint | new | `model="auto"` (preview) in production code paths | W/W/W (preview cap) |
| FIT-004 | FND-FIT-004 | lint | new | Model router with long-context prompts and no model subset | I/W/W |
| FIT-005 | FND-FIT-005 | lint | new | Dynamic values at the start of system prompts (breaks prompt caching) | I/W/W |
| FIT-006 | FND-FIT-006 | lint | new | No cache-key strategy on models where cache writes are billed `[VERIFY model list]` | I/W/W |
| FIT-007 | FND-FIT-007 | insights | new | Repeated identical prompts through the gateway with no semantic cache | I/I/W |
| FIT-008 | FND-REL-008 | doctor | exists | Provisioned throughput spillover | as existing |
| FIT-009 | FND-FIT-008 | lint | new | Decision-model output used as the sole basis of a consequential decision about people | E/E/E |

### 9.5 Production readiness (Kit PROD) — mapped into OPS, SEC, APP, PIPE, REL; packs `lint-observability`, `lint-app`, `foundry-delivery-live`, existing Doctor packs

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| PROD-001 | FND-OPS-002 | doctor | exists | Application Insights connected | as existing |
| PROD-002 | FND-OPS-011 | lint | new | Message content capture enabled in prod config (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true`) | I/W/E |
| PROD-003 | FND-OPS-012 | doctor | new | No continuous or scheduled evaluation configured (live, metadata) | I/W/E |
| PROD-004 | FND-OPS-003 | doctor | extend | Baseline alerts: add evaluation score drop and run success below 95% | as existing |
| PROD-005 | FND-OPS-013 | doctor | new | No scheduled red teaming (preview subject) | I/W/W |
| PROD-006 | FND-SEC-007 | doctor | extend | Content filter bound to every deployment including model router; custom policy not weaker than default | as existing |
| PROD-007 | FND-APP-001 | lint | new | Browser or mobile code calls Foundry or model endpoints directly | W/E/E |
| PROD-008 | FND-APP-002 | lint | new | AI code reads data stores directly instead of through an authorised tool or API | I/W/W |
| PROD-010 | FND-PIPE-006 | doctor | new | No rollback path: agent version not pinned, no previous version retained | I/W/E |
| PROD-011 | FND-REL-007 | doctor | exists | Multi-region/DR plan question | as existing |

### 9.6 AI gateway (GW) — pack `foundry-gateway`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| GW-001 | FND-COST-003 | doctor | exists | Gateway token limits exist | as existing |
| GW-002 | FND-GW-002 | doctor | exists | Token-limit/metric policies present | as existing |
| GW-003 | FND-GW-007 | doctor | new | Token metric policy with more than 5 custom dimensions or high-cardinality combinations | W/E/E |
| GW-004 | FND-GW-008 | doctor | new | Email or UPN used as a metric dimension | E/E/E |
| GW-005 | FND-GW-001 | doctor | exists | JWT validates issuer, audience and tenant | as existing |
| GW-006 | FND-GW-009 | doctor | new | Chargeback on streamed calls without noting estimated token counts | I/I/W |
| GW-007 | FND-GW-005 | doctor | exists | Gateway calls Foundry with managed identity | as existing |
| GW-008 | FND-REL-006 | doctor | exists | Gateway retry/circuit breaker | as existing |
| GW-009, EXP-004 | FND-GW-010 | doctor | new | Old AI Gateway resource type nearing end of support; migration notes `[VERIFY type name, API version, date]` | W/E/E |
| GW-010 | FND-GW-011 | doctor | new | Semantic cache policy without a Redis backend that supports vector search `[VERIFY]` | E/E/E |

### 9.7 Publishing (PUB) — packs `lint-publish`, `foundry-identity-live` (PUB-001)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| PUB-001 | FND-PUB-001 | doctor | new | Network-isolated project publishes to Teams/M365 without the documented private-publishing setting `[VERIFY property]` | W/E/E |
| PUB-002 | FND-PUB-002 | lint | new | Script or IaC patch to agent endpoint auth that drops the `responses` protocol or `AzureRbac` `[VERIFY]` | E/E/E |
| PUB-003 | FND-PUB-003 | lint | new | Teams-published agent with one session per user and no session pool or BFF (relates to HOST-009) | I/W/W |

### 9.8 Security and identity (SEC, IDN) — packs `lint-security`, `foundry-identity-live` (Doctor rules)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| SEC-001 | FND-SEC-015 | lint | new | Secrets in code or non-IaC config (keys, connection strings, SAS, PATs). Related: FND-CFG-005 (YAML/Bicep/env) | E/E/E |
| SEC-002 | FND-SEC-016 | lint | new | Key-based auth in code (`api-key` header, `AzureKeyCredential`) where Entra ID is supported | W/E/E |
| SEC-003 | FND-IDN-007 | lint | new | `DefaultAzureCredential` in production code paths | I/W/W |
| SEC-004 | FND-SEC-001/002/003 | doctor | exists | Local auth disabled on Foundry, Search, Cosmos DB | as existing |
| SEC-005 | FND-NET-001/002 | doctor | exists | Public access posture | as existing |
| SEC-006 | FND-NET-013 | doctor | new | Count of public-facing AI resources per environment above `policy.network.maxPublicEndpoints` | I/W/E |
| SEC-007 | FND-OPS-001 | doctor | exists | Diagnostic settings to Log Analytics | as existing |
| SEC-008 | FND-SEC-005 | doctor | exists in catalogue, not yet delivered (v1 gate, D-01) | Key Vault soft delete, purge protection, RBAC | as existing |
| SEC-009 | — | doctor | exists | PSRule for Azure via `advanced.psrule` adapter | — |
| SEC-010 | FND-IDN-008 | lint | new | Old role display names in docs or scripts (informational; role IDs unchanged) | I/I/I |
| EXP-003 | FND-SEC-017 | doctor | new | Key Vault secrets/certificates expiring within 30 days (metadata only) | W/E/E |
| ID-001 | FND-IDN-009 | lint | new | User-scoped downstream data called with the app identity only (no delegation / OBO) | I/W/E |
| ID-002 | FND-IDN-010 | lint | new | `x-ms-user-identity` sent; caller needs the custom impersonation data action (else 403). Related live check in IDN-014 | W/E/E |
| ID-003 | FND-IDN-011 | doctor | new | OpenAPI tool configured for OAuth identity passthrough (not supported) | W/E/E |
| ID-004 | FND-IDN-012 | lint | new | Code forwards `x-client-*` headers expecting the toolbox to pass them downstream | W/W/W |
| ID-005 | FND-IDN-013 | doctor | new | Toolbox OAuth/user-token flows without end users holding the required project role | W/E/E |
| STG-003 | FND-IDN-014 | doctor | new | Required data roles missing: memory store identity, toolbox end users, impersonation role, dashboard readers. Related: FND-IDN-002, FND-RUN-001 | W/E/E |

### 9.9 Delivery pipeline (PIPE, OPS) — packs `lint-pipeline`, `foundry-delivery-live` (PIPE-006/009)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| REL-001 | FND-OPS-007 | lint | exists → product moves to lint | CI/CD pipeline exists | as existing |
| REL-002 | FND-PIPE-001 | lint | new | No IaC for deployments, agents or toolboxes (manual portal changes) | I/W/E |
| REL-003 | FND-ENV-001 | doctor | exists | Environments do not share resource groups | as existing |
| REL-004 | FND-PIPE-002 | lint | new | Prod deployment job without approval gate or protected environment | I/W/E |
| REL-005 | FND-OPS-008 | lint | exists → product moves to lint | Evaluations run before promotion | as existing |
| REL-006 | FND-PIPE-003 | lint | new | Pipeline uses stored secrets instead of OIDC workload identity federation | W/E/E |
| REL-007 | FND-PIPE-004 | lint | new | Foundry Doctor not run in the pipeline | I/W/W |
| REL-008 | FND-PIPE-005 | lint | new | No teardown of ephemeral or PR environments | I/W/W |
| STG-001 | FND-PIPE-007 | lint | new | No load test at `capacity.peakConcurrentSessions` | I/W/E |
| STG-005 | FND-PIPE-008 | lint | new | IaC change touches one-way settings (see NET-019) without an approval label | W/E/E |
| DRF-002 | FND-PIPE-009 | doctor | new | Live: agent version in prod created outside the pipeline | I/W/E |
| STG-002 | FND-EVL-001 | lint | new | Evaluation dataset quality: duplicates, fewer than 10 items per intent, no adversarial or should-refuse cases, ground truth older than 180 days | I/W/E |

Moving FND-OPS-007 and FND-OPS-008 to `product: lint` is allowed because their evidence is repository files (L0); their IDs and severities are unchanged.

### 9.10 Agent configuration (AGT) — packs `lint-agents`, `foundry-delivery-live` (AGT-008), `foundry-identity-live` (AGT-013)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| CFG-001 | FND-AGT-001 | lint | new | Downstream API keys or OAuth tokens in agent code instead of a project connection | E/E/E |
| CFG-002 | FND-AGT-002 | lint | new | Toolbox with more than 15 tools and no tool search | I/W/W |
| CFG-003 | FND-AGT-003 | lint | new | Toolbox tool without a description | W/W/W |
| CFG-004 | FND-AGT-004 | lint | new | Two unnamed tools of the same type in one toolbox (`invalid_payload`) | E/E/E |
| CFG-005 | FND-AGT-005 | lint | new | Prod agent on a version-specific toolbox endpoint without a documented reason | I/I/W |
| CFG-006 | FND-AGT-006 | lint | new | SKILL.md invalid (name pattern, length, quoted YAML, description over 1,024 characters) | E/E/E |
| CFG-007 | FND-AGT-007 | lint | new | SKILL.md over 500 lines without `references/` | I/W/W |
| CFG-008 | FND-AGT-008 | doctor | new | Skill default version promoted without an evaluation record | I/W/E |
| CFG-009 | FND-AGT-009 | lint | new | Prompt hygiene: dynamic content early, no refusal/escalation section, no tool-use rules, over length budget | I/W/W |
| CFG-010 | FND-AGT-010 | lint | new | Untrusted tool/document content inserted without delimiting or injection guidance | W/W/E |
| CFG-011 | FND-AGT-011 | lint | new | MCP server without auth, or write-capable MCP tools with approval disabled. Related: FND-CFG-008 | W/E/E |
| CFG-012 | FND-AGT-012 | lint | new | Non-Microsoft tool or MCP server with no data-handling note | I/W/W |
| CFG-013 | FND-AGT-013 | doctor | new | Connectors with broad scopes or shared service accounts | W/W/E |
| CFG-014 | FND-AGT-014 | lint | new | Harness-managed fields set on a Copilot-harness prompt agent `[VERIFY field list]` | W/W/W (preview cap) |
| CFG-015 | FND-AGT-015 | lint | new | More than 50 top-level skill references on a harness agent `[VERIFY]` | W/W/W (preview cap) |

### 9.11 Memory (MEM) — packs `lint-memory`, `foundry-isolation-live`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| MEM-001 | FND-MEM-001 | lint | new | Memory search scope not per user (`{{$userId}}` or equivalent) | W/E/E |
| MEM-002 | FND-MEM-002 | lint | new | Low-level memory calls with a static scope shared across users | W/E/E |
| MEM-003 | FND-MEM-003 | lint | new | Profile extraction without exclusions for sensitive data | I/W/W |
| MEM-004 | FND-MEM-004 | lint | new | No default TTL or retention on the memory store | I/W/W |
| MEM-005 | FND-MEM-005 | lint | new | No "forget me" path | I/W/E |
| MEM-006 | FND-MEM-006 | doctor | new | Memory store identity lacks the OpenAI user role (writes fail with 401) | W/E/E |
| MEM-007 | FND-MEM-007 | lint | new | Memory (preview) used in prod | I/W/W |
| MEM-008 | FND-MEM-008 | lint | new | Memory user ID header set from untrusted client input | W/E/E |

### 9.12 Network and egress (NET) — packs `foundry-isolation-live` (Doctor rules), `lint-observability` (NET-020)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| NET-SRCH-001 | FND-NET-012 | doctor | new | Search private inbound but skills/vectorizers egress publicly | W/W/E |
| NET-001 | FND-NET-014 | doctor | new | Private inbound endpoint but public egress. Related: FND-SEC-011 | I/W/E |
| NET-002 | FND-NET-015 | doctor | new | Hosted agent with no egress policy in test or prod | I/W/E |
| NET-003 | FND-NET-016 | doctor | new | Egress policy in audit mode in prod | I/W/E |
| NET-004 | FND-NET-017 | doctor | new | Egress default allow or wildcard FQDN rules | W/E/E |
| NET-005 | FND-NET-018 | doctor | new | Egress transform rules (preview) | I/W/W |
| NET-006 | FND-NET-019 | doctor | new | Managed VNet outbound mode change in an IaC diff (one-way) | W/E/E |
| NET-007 | FND-NET-020 | lint | new | TLS inspection with private CA on telemetry destinations (stops export) | W/W/E |
| NET-008 | FND-NET-021 | doctor | new | BYO-AKS hosted agents with egress allowed in only one of proxy or firewall `[VERIFY]` | W/W/W (preview cap) |
| NET-009 | FND-NET-004 | doctor | exists | Agent subnet delegation and sizing | as existing |

### 9.13 Isolation (ISO) — packs `lint-isolation`, `foundry-isolation-live`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| ISO-001 | FND-ISO-001 | doctor | new | End-user callers hold Foundry User (or equivalent data actions) on the project and can list, get, stop and delete every session | W/E/E |
| ISO-002 | FND-ISO-002 | lint | new | Session ID taken from client input without a server-side user-to-session map | W/E/E |
| ISO-003 | FND-ISO-003 | lint | new | Code, plugins or instructions loaded from upload-writable paths | E/E/E |
| ISO-004 | FND-ISO-004 | lint | new | Multiplexed session writes files, rows or cache without a per-user partition key | W/E/E |
| ISO-005 | FND-ISO-005 | lint | new | Session reused across jobs without cleaning per-job files | I/W/W |
| ISO-006 | FND-ISO-006 | lint | new | Download endpoint returns session files without an ownership check | E/E/E |
| ISO-007 | FND-ISO-007 | lint | new | Session ID format outside 8–128 characters of `[A-Za-z0-9_-]` | E/E/E |
| ISO-008 | FND-ISO-008 | lint | new | Invocations protocol: session ID not sent as `?agent_session_id=` | E/E/E |
| ISO-009 | FND-ISO-009 | lint | new | Isolation-key headers on container protocol 2.0.0 (400 error) | E/E/E |
| ISO-010 | FND-ISO-010 | doctor | new | Hosted agent on container protocol 1.0.0 (unsupported) | E/E/E |
| ISO-011 | FND-ISO-011 | lint | new | Upload without size (50 MB) or content-type check | I/W/W |
| ISO-012 | FND-ISO-012 | lint | new | Delegated user identity not repeated on session and file operations | W/E/E |

### 9.14 Hosted agents (HOST, COST) — packs `lint-isolation`, `insights-hosted`, `foundry-delivery-live` (HOST-011)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| HOST-001 | FND-HOST-001 | insights | new | Idle timeout above 1.5 × observed p90 user return gap (cost waste) | I/W/W |
| HOST-002 | FND-HOST-002 | insights | new | Idle timeout below observed p50 return gap (cold starts) | I/W/W |
| HOST-003 | FND-HOST-003 | lint | new | Batch callers never stop sessions when work completes | I/W/W |
| HOST-004 | FND-HOST-004 | insights | new | Memory allocation over 2 × observed peak for 7 days `[VERIFY metric exists]` | I/I/W |
| HOST-005 | FND-HOST-005 | insights | new | CPU p95 under 20% for 7 days `[VERIFY metric exists]` | I/I/W |
| HOST-006 | FND-HOST-006 | lint | new | High-volume caller creates a new session per call | W/W/E |
| HOST-007 | FND-HOST-007 | lint | new | `session_quota_exceeded` handling waits for `Retry-After` (not sent) or has no backoff | W/E/E |
| HOST-008 | FND-HOST-008 | insights | new | Many-user app with one session per user and no pool (multiplexing ratio below 0.2) | I/W/E |
| HOST-009 | FND-HOST-009 | lint | new | Multi-user app without a backend-for-frontend owning user-to-session mapping (design note output) | I/W/W |
| HOST-010 | FND-HOST-010 | lint | new | Python image without `PYTHONNOUSERSITE=1` | W/W/W |
| HOST-011 | FND-HOST-011 | doctor | new | Prod endpoint routed to `@latest` instead of a pinned version | I/W/E |
| STG-004 | FND-HOST-012 | lint | new | No session-pinned rollout plan (running sessions keep their version) | I/W/W |
| HOST-012 | FND-COST-005 | insights | new | Informational hosted compute estimate (vCPU-hours and GiB-hours, active plus idle) | I/I/I |

### 9.15 Observability (OPS) — packs `lint-observability`, `foundry-delivery-live` (OPS-016/017)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| OPS-001 | FND-OPS-014 | lint | new | No OpenTelemetry tracing configured in app code | W/E/E |
| OPS-002 | FND-OPS-015 | lint | new | No custom dimensions for agent, version, deployment, environment, team, hashed user | I/W/W |
| OPS-003 | FND-OPS-016 | doctor | new | App Insights custom metrics without dimensions while gateway token metrics are used `[VERIFY property]` | W/W/E |
| OPS-004 | FND-OPS-017 | doctor | new | Protected Log Analytics tables but no reader role for dashboard viewers | I/W/W |
| OPS-005 | FND-OPS-003 | doctor | exists | Baseline alerts exist | as existing |
| OPS-006 | FND-OPS-006 | doctor | exists | Log retention meets policy | as existing |

### 9.16 Application code (APP) — pack `lint-app`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| DEV-001 | FND-APP-003 | lint | new | Retry without exponential backoff and jitter on 429/5xx | W/W/E |
| DEV-002 | FND-APP-004 | lint | new | No timeout on model, tool or search calls | W/W/E |
| DEV-003 | FND-APP-005 | lint | new | No streaming for user-facing chat | I/I/W |
| DEV-004 | FND-APP-006 | lint | new | No output token limit on calls | I/W/W |
| DEV-005 | FND-APP-007 | lint | new | Unbounded conversation history each turn | I/W/W |
| DEV-006 | FND-APP-008 | lint | new | Tool outputs passed to the model without a size cap | I/W/W |
| DEV-007 | FND-APP-009 | lint | new | `az rest` to the Foundry data plane without the correct resource audience | W/W/W |
| DEV-900 | — | engine | exists | Expired suppressions are handled by the existing adoption model | — |

### 9.17 Retrieval (RET) — packs `lint-retrieval`, `retrieval-lab`, `foundry-iq` (RET-006)

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| RET-001 | FND-RET-001 | lint | new | RAG app with no golden set | I/W/E |
| RET-002 | FND-RET-002 | retrieval-lab | new | Golden set schema invalid | E/E/E |
| RET-003 | FND-RET-003 | retrieval-lab | new | Golden set too small (< 50 queries or < 3 labelled docs per query) | I/W/W |
| RET-004 | FND-RET-004 | retrieval-lab | new | Duplicate queries or leakage into few-shot prompt examples | W/W/E |
| RET-005 | FND-RET-005 | lint | new | No thresholds file | I/W/W |
| RET-006 | FND-RET-006 | doctor | new | Latest Retrieval Lab result below thresholds (reads the metrics file only, L0) | W/E/E |
| RET-007 | FND-RET-007 | retrieval-lab | new | Golden labels reference document keys that no longer exist | W/W/E |

### 9.18 Traces and orphans (TRC, ORP, drift) — packs `insights-traces`, `insights-hygiene`

| Kit ID | New ID | Product | Status | Rule | Sev |
|---|---|---|---|---|---|
| TRC-001..008 | FND-TRC-001..008 | insights | new | Tool loops; swallowed tool errors; oversized tool output; agent p95 over 10 s or one span type over 50% of time; run success under 95%; cache hit under 20% on long prompts; tokens per turn up 30% after a version change; tool search no-match over 10% | as Kit |
| DRF-001 | FND-RUN-008 | doctor | extend | Drift now also covers content filter, toolbox default version and egress rules | as existing |
| ORP-001..004 | FND-ORP-001..004 | insights | new | Deployments with no traffic in 30 days; unused indexes, toolboxes, skills, memory stores, connections; stopped sessions near the 30-day deletion; old ephemeral environments | I/I/W (ORP-004 I/W/W) |

**Totals:** 161 new rules (149 listed individually plus FND-TRC-001..008 and FND-ORP-001..004), 4 existing rules extended (FND-IQ-012, FND-OPS-003, FND-SEC-007, FND-RUN-008), 2 existing rules moved to Lint (FND-OPS-007, FND-OPS-008), and the other existing rules unchanged. GitHub Copilot must regenerate `docs/rule-catalog.md`, the packs and the profiles from the catalogue; never hand-edit generated files.

---

## 10. Product specifications

### 10.1 Foundry Rules (catalogue)

| ID | Requirement |
|---|---|
| R-01 | Catalogue stays at `foundry-doctor/rules/catalog/<group>/FND-*.yaml`, embedded in the binary (`rules/embed.go`). |
| R-02 | Schema gains the fields in 8.1; `cmd/rulecatalog` validates them, including that `dataAccess` is allowed for `product`. |
| R-03 | Packs (`rules/packs/*.yaml`) and profiles are **generated** from the `packs` and `severity` fields. A CI check fails on drift. |
| R-04 | `docs/rule-catalog.md` gains columns for product, pack and data access. |
| R-05 | A public JSON export (`rules/export/catalog.json`) is generated for other tools and for Copilot Skills. |
| R-06 | `foundry-doctor rules list [--product] [--pack] [--group] [--format]` and `rules show <id>` print the catalogue (alias of `explain` for one rule). |

### 10.2 Foundry Doctor (existing product)

| ID | Requirement |
|---|---|
| D-01 | Finish the v1 gates: live FND-IDN-002 and FND-NET-002 (verify `properties.subnet.id` from a primary source first), FND-SEC-005; run the deferred Go and security reviews (ADR-019); rerun full verification; update the hand-off. |
| D-02 | Honour `rules.packs`; new Doctor packs (6.1) are off by default. |
| D-03 | Add the new Doctor rules from section 9 in packs `foundry-lifecycle`, `foundry-isolation-live`, `foundry-iq` and `foundry-gateway`. Live rules use existing probe classes and the transport allow-list; add allow-listed hosts only with an ADR. |
| D-04 | `assess waf` includes Lint findings when a Lint report is passed with `--include <lint-report.json>`, so one evidence pack covers both. |
| D-05 | Build `--export-tool-config <dir>` with the PSRule exporter as its first target. |
| D-06 | Terraform: **out of scope for v1 of the suite.** Lint's `structured` detector may read `.tf` text for a small set of rules; record the limitation. |
| D-07 | `doctor` prints a one-line hint when a Lint pack is enabled but Lint has not run ("run `foundry-doctor lint` for code checks"). |

### 10.3 Foundry Lint (new)

**Commands**

```
foundry-doctor lint [path] [--packs <ids>] [--rules <selector>] [--profile dev|test|prod]
                    [--changed [--base <ref>]] [--format console|json|markdown|sarif]
                    [--out <path>] [--fail-on <level>] [--baseline <file>] [--strict]
foundry-doctor fix  [--rules <selector>] [--out fix.patch] [--apply] [--yes]
foundry-doctor packs list | show <pack> | enable <pack> | disable <pack>
foundry-doctor init [--non-interactive] [--products lint,doctor,insights] [--packs …]
```

| ID | Requirement |
|---|---|
| L-01 | L0 only. The network-free set is `internal/source`, `internal/lint/...`, `internal/fix`, and the shared packages Lint uses: config, selector, findings, fingerprint, baseline, suppressions, report and exit codes. A unit test asserts that no package in this set can reach `net/http`, `net` dialers or the Azure SDK in its import graph. LLM explanation and any HTTP code stay in packages outside the set; if a shared package needs them today, split it during M0. |
| L-02 | Shares selector, profiles, baseline, suppressions, report formats and exit codes with `doctor`. |
| L-03 | Inline suppressions: `foundry-doctor: ignore FND-ISO-002 reason="…" owner="…" expires=YYYY-MM-DD` in the comment syntax of the file. Missing reason or expiry is itself a finding at warning. Expired suppressions behave as in doctor. |
| L-04 | Fingerprint key for code findings = rule ID + file + normalised matched text hash (whitespace collapsed, literals of secrets replaced by length class) + occurrence index (0 for the first identical normalised match in the file, 1 for the next, in file order), so moving lines does not create new findings and identical matches stay distinct. |
| L-05 | Secret values are never printed. Evidence shows the variable or key name, the file and line, and `[REDACTED]` (reuse `internal/findings` redaction). |
| L-06 | Dataset rules print row numbers and counts, never row content. |
| L-07 | `--changed` limits to files changed against `--base` (default merge base with the default branch) and still runs repository-level `presence` rules. |
| L-08 | Performance: 5,000 files in under 10 seconds on a 4-core runner; per-file timeout 2 seconds; files over `maxFileBytes` skipped with a skip record. |
| L-09 | `init` detects the project shape (azure.yaml hosts, SDK imports, pipeline files, Search clients, hosted-agent Dockerfiles) and proposes packs with a one-line reason each; writes `.foundry-doctor/config.yaml`, an optional GitHub Actions workflow and an optional pre-commit hook. |
| L-10 | Port foundry-preview-scan logic into PRV rules; keep its Python script inside the `foundry-preview-scan` skill as a fallback; add a parity test comparing both on the same fixtures. |

### 10.4 Foundry Insights (new)

**Commands**

```
foundry-doctor insights probe                       # samples recent spans; reports which attribute names exist
foundry-doctor insights query <KQL-ID> [--param k=v] [--format table|json|csv]
foundry-doctor insights check [--packs insights-traces,insights-hosted,insights-hygiene]
foundry-doctor insights render --target workbook|grafana|kql --out infra/dashboards/
foundry-doctor insights report --audience manager|finops|sre|developer --out report.html
foundry-doctor insights advise sizing|sessions|multiplexing|bff [--agent <name>]
```

| ID | Requirement |
|---|---|
| I-01 | L3, plus L1 to discover workspace and resources and L0 to read `.foundry-doctor/config.yaml`, idle-timeout settings in IaC and Lint/Doctor JSON reports (advisors `sessions` and `bff`). No prompt or completion content in any query result; enforced by the KQL static check (7.5). |
| I-02 | `check` turns TRC, HOST (telemetry), FIT-007, IQ-020 and ORP rules into normal findings with the shared report format and exit codes. Telemetry rules default to warning at most in `dev`. |
| I-03 | `probe` reports, for each attribute in the attribute map, whether it was seen and how often, and suggests a map override. All queries read names from the map. |
| I-04 | `render` writes files only and prints the `az` or `azd` commands to deploy them; it never deploys (D10). |
| I-05 | `report` produces one self-contained HTML or Markdown page per audience (11.4). No user identifiers; hashed IDs only in FinOps drill-down tables and only above the k-anonymity threshold. |
| I-06 | `advise` prints a recommendation, the evidence (percentiles, counts), the assumptions, the estimated monthly cost effect from `insights.prices` and the confidence. Advisors never change configuration. |
| I-07 | Costs: token cost = tokens × price table; hosted compute = (vCPU × vCPU-hour price + GiB × GiB-hour price) × allocated hours. Default prices are list prices with a `lastVerified` date; reports show "estimate" and the price date. The portal agent cost view covers model calls only; reports say so. |
| I-08 | Per-user cost uses log-based queries, never metric dimensions. |

### 10.5 Foundry Retrieval Lab (new, Python)

**Package:** `retrieval-lab/` in the monorepo, published as `foundry-retrieval-lab`, CLI `retrieval-lab`. Python 3.11+. Core metrics use the standard library; `azure-search-documents`, `azure-identity` and `azure-ai-evaluation` are optional extras.

```
retrieval-lab init                         # scaffolds golden/qrels.jsonl, golden/queries.jsonl, golden/thresholds.yaml, eval.yaml
retrieval-lab validate                     # RET-002..004 checks; prints counts only
retrieval-lab run --config eval.yaml       # queries the index or knowledge base (read-only), computes metrics
retrieval-lab compare A.json B.json        # side-by-side deltas, pass/fail against thresholds
retrieval-lab optimize --plan              # proposes index experiments; writes variant definitions
retrieval-lab optimize --run [--apply-to-dev]   # runs experiments; creates exp- indexes only with --apply-to-dev
retrieval-lab stale-labels                 # RET-007: labelled keys missing from the index (key lookups only)
```

| ID | Requirement |
|---|---|
| RL-01 | Golden set format: `queries.jsonl` (`query_id`, `query`, optional `intent`, `filters`) and `qrels.jsonl` (`query_id`, `doc_key`, `label` 0–4). Labels use the document key field, not chunk IDs, wherever the index allows. |
| RL-02 | Metrics at k (configurable, default 5 and 10): precision, recall, F1, MRR, NDCG (graded gains), hit rate; per query and averaged; also per `intent`. Relevance threshold for binary metrics configurable (default label ≥ 2). |
| RL-03 | Optional `--foundry-evaluator` runs the Foundry document retrieval evaluator and records its outputs alongside; precision, recall and F1 are always computed locally. |
| RL-04 | Result file `retrieval-results.json` contains metrics, configuration, index name, timestamps and **no query text or document content** (query IDs only). Doctor rule FND-RET-006 reads it. A separate `--debug-out` file with content is opt-in and git-ignored by `init`. |
| RL-05 | `optimize --plan` reads the index definition (L2) and proposes experiments, each with expected effect and risk: hybrid versus vector-only (only adopt vector-only with no metric loss beyond the threshold); scalar or binary quantization; MRL dimension truncation; `Edm.Half`; `retrievable: false` on vectors; HNSW parameters; semantic ranker on/off; knowledge base reasoning effort levels; agentic retrieval / knowledge base with several sources versus direct index queries. |
| RL-06 | `optimize --run --apply-to-dev` creates indexes named `exp-<base>-<variant>` only when the Search service carries the tag `environment=dev` (or is listed in `retrieval.devServices`), asks for confirmation, and prints cost and clean-up commands. Without the flag it only queries existing indexes. |
| RL-07 | Guidance printed in `run`: retrieval evaluation is not a per-PR gate (labels can go stale on reindex); run nightly or before index changes. |

### 10.6 Foundry Copilot Skills (new)

Folder `copilot-skills/`. Each skill follows the skill-authoring rules: lowercase hyphenated folder name equal to `name`, a description with triggers and a "Do NOT use" line, workflow steps, guardrails, output format, `metadata.json` with `platforms: ["github-copilot"]`.

| Skill | Calls | Triggers | Do NOT use for |
|---|---|---|---|
| `foundry-doctor` (umbrella) | routes to the skills below | "Is this repo ready for production on Foundry?" | single-area questions when a specific skill matches |
| `foundry-preview-scan` | `lint --packs lint-preview`; fallback to its Python script | "Will disabling preview features break us?" | other lint areas |
| `foundry-lint` | `lint`, `fix`, `explain` | "Check my code / agents / prompts", "Fix the safe findings" | Azure state |
| `foundry-deploy-check` | `doctor`, `preflight`, `compare` | "Will this deploy?", "What differs between dev and prod?" | code quality |
| `foundry-runtime-check` | `runtime` | "Why is my agent failing?" | cost or latency |
| `foundry-insights` | `insights *` | "What is costing us?", "Where is latency?", "Is my hosted agent sized right?", "Should we use a BFF?" | pass/fail validation |
| `foundry-retrieval-lab` | `retrieval-lab *` | "Create a golden set", "Measure search precision and recall", "Can my index be cheaper?" | infrastructure checks |

| ID | Requirement |
|---|---|
| S-01 | Skills contain no rules. They run a command, read its JSON, and summarise. |
| S-02 | Chat output: one-line verdict, a table (severity, rule, location, fix), then at most three next steps. Never paste secrets or document content. |
| S-03 | If the binary is missing, the skill gives install instructions (and, for preview scan only, runs the fallback script). |
| S-04 | Skills never run `fix --apply`, `optimize --apply-to-dev` or any deploy command without the user asking in the same turn. |

### 10.7 PSRule exporter (former foundry-rules)

| ID | Requirement |
|---|---|
| X-01 | Move `foundry-rules/tools/*` to `foundry-doctor/exporters/psrule/` and generated output to `exporters/psrule/out/` (or keep publishing to `foundry-rules/` as generated output; choose one in ADR-031). |
| X-02 | Only Doctor rules with `dataAccess: source` and a single-object property check are exported; everything else stays a `Foundry.NotEvaluated` placeholder. The README states the evaluated count, generated, never hand-written. |
| X-03 | CI regenerates on every catalogue change and runs `verify.py` and the fixture check. |
| X-04 | `foundry-rules/README.md` becomes a pointer for one release, then the folder is generated output only. |

---

## 11. Insights catalogue: dashboards, queries, attribute map, reports, advisors

### 11.1 Dashboards (rendered by `insights render`)

| Dashboard | Audience | Panels |
|---|---|---|
| Developer / SRE | developers, SRE | p50/p95/p99 latency per model, agent, tool, MCP server, search and memory call; share of request time by span type; time to first token; error and 429 rate by deployment; run success rate; slowest 20 traces with links |
| Operations | operations | active sessions over time; daily, weekly and monthly active users (hashed, k-anonymous); sessions per user; inter-turn gap distribution against idle timeout; cold starts; `session_quota_exceeded`; tool search hit rate and top tools; egress denies |
| FinOps | budget owners | tokens and estimated cost per model, deployment, agent, team and hashed user; input, output, cached input; hosted compute hours from Cost Management; budget burn-down; cost per conversation; anomalies |
| Quality and safety | product, responsible AI | evaluation scores over time; red-team attack success rate; content filter blocks by category; groundedness trend; Retrieval Lab results (precision, recall, F1, NDCG) over time |
| Manager | managers | readiness per environment (from Doctor and Lint reports); top five risks; adoption, cost and quality trends; open high-severity findings; items expiring (models, gateway type, suppressions, certificates) |

Formats: Azure Workbook JSON (primary), Grafana JSON, raw `.kql`. Every dashboard takes workspace, time range, environment, agent and deployment parameters.

### 11.2 KQL catalogue (`internal/insights/kql/*.kql`, embedded)

Each file starts with a header: `id`, `title`, `audience`, `tables`, `attributes`, `params`, `aggregates: true`, `lastVerified`. The static check rejects a file without `aggregates: true` or with forbidden columns.

| ID | Purpose |
|---|---|
| KQL-LAT-001 | p50/p95/p99 duration by span type (model, tool, MCP, search, memory, agent run) |
| KQL-LAT-002 | Bottleneck share: each span type's share of root duration; top contributors |
| KQL-LAT-003 | Time to first token where emitted |
| KQL-ERR-001 | Error and 429 rates by deployment and agent |
| KQL-TOK-001 | Tokens by model, deployment, agent and day (input, output, cached) |
| KQL-TOK-002 | Tokens per hashed user and per team; top 20 above k-anonymity |
| KQL-TOK-003 | Gateway token metrics by subscription, API and dimension |
| KQL-COST-001 | Estimated cost = tokens × price table |
| KQL-SES-001 | Active sessions per 5 minutes |
| KQL-SES-002 | Inter-turn gap percentiles per agent (HOST-001/002) |
| KQL-SES-003 | Distinct active users per day, week, month |
| KQL-SES-004 | Peak concurrent turns versus active users (multiplexing ratio, HOST-008) |
| KQL-TOOL-001 | Tool calls by tool: count, success rate, p95 latency |
| KQL-TOOL-002 | Tool search queries with no match (TRC-008) |
| KQL-TRC-001..008 | Queries behind TRC rules |
| KQL-EVAL-001 | Evaluation scores over time |
| KQL-HOST-001 | Hosted agent resource use per session `[VERIFY metric availability]` |
| KQL-ORP-001 | Deployments and tools with no traffic in 30 days |

### 11.3 Attribute map

OpenTelemetry GenAI semantic conventions still change. All attribute and table names live in `internal/insights/kql/attributes/default.json` (for example the operation name, model, agent name, agent version, tool name, token counts, session ID, user ID) `[VERIFY each name against live telemetry with insights probe]`. A project can override it with `insights.attributes: <path>`. Queries reference map keys, never literal attribute names.

### 11.4 Reports

| Audience | Content | Length |
|---|---|---|
| manager | readiness per environment, trend since last report, top five risks in plain language, cost trend and cost per conversation, quality trend, adoption, expiring items | one page |
| finops | cost by model, deployment, agent, team; hashed-user top N; hosted compute; idle-time cost; savings opportunities from advisors with estimated monthly effect | two pages |
| sre | latency percentiles, bottleneck share, errors and throttling, slowest traces, TRC findings | two pages |
| developer | TRC findings with trace links, tool search misses, cache hit rate, token growth after version changes | one page |

Every report states the time range, data sources, price date, k-anonymity threshold and that figures are estimates.

### 11.5 Advisors

| Advisor | Inputs | Logic | Output |
|---|---|---|---|
| `sizing` | allocated vCPU and memory (L1), resource use (L3, if available) | Recommend memory at peak × 1.3 and CPU at p95 × 1.5, rounded to supported sizes `[VERIFY supported sizes]`. If resource metrics are not available, say so and fall back to configuration review only. | Recommended size, evidence, monthly cost effect |
| `sessions` | idle timeout (L0/L1), inter-turn gaps (L3) | Recommend timeout between p50 and p90 return gap, inside the allowed range (2–240 minutes). Show the cold-start rate and idle cost for current and recommended values. | Recommended timeout, trade-off table |
| `multiplexing` | active users, peak concurrent turns, quota errors | Recommend a session pool when peak concurrent turns ÷ active users < 0.2 or quota errors occur. Pool size = peak concurrent turns × 1.2 (configurable). Strategy: sticky, least loaded. | Yes/no, pool size, risks (per-user data partitioning, ISO-004) |
| `bff` | `capacity.*`, channel, Lint findings HOST-009, ISO-002, ISO-006 | Recommend a backend-for-frontend when any is true: expected users > 50; channel Teams, M365 or ISV gateway; per-user chargeback needed; multiplexing planned; per-user rate limiting needed. | Design note: responsibilities (auth, user-to-session map, pool, rate limits, telemetry tags, file ownership checks), required role, links |

---

## 12. Proposed user experience

### 12.1 Install and first run

```
# Go binary (Doctor, Lint, Insights) — existing install scripts
bash scripts/install.sh v0.2.0               # Linux
pwsh scripts/install.ps1 -Version v0.2.0     # Windows
azd extension install foundry ...            # or as an azd extension [existing flow]

# Optional
pip install foundry-retrieval-lab            # Retrieval Lab
# GitHub Copilot skills: copy copilot-skills/<skill>/ into .github/skills/ (or install via your skills registry)

foundry-doctor init
```

`init` (interactive, or flags for CI):

```
Foundry Doctor init

Detected
  azure.yaml with 2 hosted agents and 1 prompt agent
  Python app using azure-ai-projects, azure-search-documents
  GitHub Actions workflows (2)
  Dockerfile for hosted agent "support-agent"

Which products do you want?
  [x] Lint      code, agents, prompts, pipelines (no Azure access)
  [x] Doctor    infrastructure, deployment preflight, runtime health
  [ ] Insights  cost, latency and usage from telemetry (needs Log Analytics)
  [ ] Retrieval Lab  search quality (separate Python package)

Suggested packs (space to toggle)
  [x] foundry-core        azure.yaml found
  [x] lint-preview        Foundry SDK calls found
  [x] lint-security       always recommended
  [x] lint-app            model calls found
  [x] lint-isolation      hosted agents and file uploads found
  [x] lint-agents         prompt agent and toolbox found
  [ ] foundry-iq          Search client found (needs --iq-metadata for full checks)
  [ ] lint-pipeline       workflows found

Profile for this branch: test
Write GitHub Actions workflow? yes
Write pre-commit hook? no

Wrote .foundry-doctor/config.yaml, .github/workflows/foundry-doctor.yml
Next: foundry-doctor lint
```

### 12.2 Console output (shared by all products)

```
Foundry Doctor 0.2.0 · lint · profile test · 412 files · 6 packs · 74 rules · 2.8s

ERROR  FND-ISO-003  src/agent/loader.py:42
       Loads Python modules from the session upload folder.
       Why: uploads are untrusted; a user could change agent behaviour.
       Fix: load code only from the image; treat uploads as data.
       More: foundry-doctor explain FND-ISO-003

ERROR  FND-SEC-016  src/clients/search.py:18
       AzureKeyCredential used for Azure AI Search.
       Fix: use a managed identity credential and RBAC.   [fix: suggested]

WARN   FND-PRV-001  src/clients/agents.py:77
       api-version 2026-11-01-preview on a project endpoint call.
       Effect: fails with 403 PreviewFeaturesDisabled if preview features are disabled.

SKIP   FND-ISO-001  needs Doctor runtime (role assignments) — run: foundry-doctor runtime

Summary  errors 2 · warnings 7 · info 11 · skipped 3 · suppressed 2 (1 expires in 6 days)
Exit 1 (fail-on error)
```

Colours: red error, yellow warning, cyan info, grey skipped; `--no-color` and `NO_COLOR` respected.

### 12.3 GitHub Copilot experience

| Developer says | What happens |
|---|---|
| "Is this repo ready for production on Foundry?" | Umbrella skill runs `lint --profile prod` and, if signed in, `doctor --profile prod`; shows blockers first, grouped by product; offers `fix` for safe items. |
| "Will disabling preview features break us?" | `foundry-preview-scan` runs the PRV pack; lists files and lines with scope (project endpoint, account, ARM). |
| "Can one user see another user's files?" | `foundry-lint` runs ISO and MEM packs; if signed in, `foundry-runtime-check` runs ISO-001; explains the BFF pattern. |
| "Is my hosted agent sized right?" | `foundry-insights` runs `advise sizing` and `advise sessions`; shows recommendation, evidence and monthly cost effect. |
| "Which models retire soon?" | `foundry-deploy-check` runs the lifecycle pack live; writes a migration checklist per deployment. |
| "Build dashboards for our project" | `foundry-insights` runs `render --target workbook`; prints deploy commands; deploys nothing. |
| "Create a golden set and measure search" | `foundry-retrieval-lab` runs `init`, explains labels 0–4, then `validate` and `run`. |
| "Can my index be cheaper?" | `foundry-retrieval-lab` runs `optimize --plan`; lists experiments with expected effect; asks before `--apply-to-dev`. |
| "Explain FND-ISO-001" | `explain` output, including related rules in other products. |

### 12.4 Pull requests and CI

- The generated workflow runs `lint --changed` on every PR and `doctor --local` when IaC changes; uploads SARIF to code scanning (inline annotations).
- Job summary: new versus baselined findings, blockers, expiring suppressions, links to `explain`.
- Optional single PR comment for new errors, edited on re-run.
- FND-PIPE-008 / FND-NET-019 require an `approved-network-change` label (name configurable).
- Nightly workflow (optional): `retrieval-lab run`, `insights check`, `insights report --audience manager` as artifacts.

### 12.5 Environment gates (profiles)

| Profile | Default behaviour |
|---|---|
| dev | Fails only on platform-basis errors; Lint and Doctor run offline; preview subjects warn. |
| test | Fails on `error`; Doctor preflight runs if credentials exist; Retrieval Lab thresholds checked if a result file exists. |
| prod | Fails on `error`; requires evaluation evidence (FND-OPS-008, FND-OPS-012), isolation (ISO), egress policy (FND-NET-015/016), no expired suppressions, and `--strict` (skips count). |

### 12.6 VS Code

- v1: SARIF Viewer support; `tasks.json` template "Foundry Doctor: lint".
- Later: extension running `lint --changed --format json` on save with quick fixes for `safe` fixes.

---

## 13. Data contracts

### 13.1 Finding and report

Reuse `schemas/report.schema.json`. Additive changes (bump `schemaVersion` minor):

- `finding.product`, `finding.pack`, `finding.dataAccess`, `finding.relatedRules`, `finding.fixClass`.
- `report.products` (which ran), `report.packs` (enabled packs and rule counts).
- `skippedCheck.missingCapability` gains `doctor-live`, `insights`, `retrieval-results`.

### 13.2 SARIF

Reuse `annotate --format sarif` mapping. Add `properties.product`, `properties.pack`, `properties.fixClass`. Use `partialFingerprints.foundryDoctor/v3` from the existing fingerprint.

### 13.3 Insights result (`schemas/insights-result.schema.json`, new)

`{ schemaVersion, tool, queryId, parameters, timeRange, workspaceHash, rows: [ … aggregated … ], suppressedGroups, attributesMap, generatedAt }` — no user identifiers except per-run hashes (7.5); `parameters` never contains the run key or salt; `suppressedGroups` counts groups hidden by k-anonymity.

### 13.4 Retrieval Lab result (`retrieval-lab/schemas/retrieval-results.schema.json`, new)

`{ schemaVersion, tool, index | knowledgeBase, config, k: [5,10], metrics: { precision, recall, f1, mrr, ndcg, hitRate }, byIntent, perQuery: [ { queryId, metrics } ], thresholds, passed, generatedAt }` — no query text, no document content.

### 13.5 Pack (extend `schemas/pack.schema.json`)

`{ schema: pack-v2, id, version, product, description, defaultEnabled, detects: [ … ], rules: [ … ] }`.

### 13.6 Lifecycle tracking (`.foundry-doctor/lifecycle.yaml`, new)

`models: [ { deployment, model, version, kind: base|fine-tuned, retirement, owner, replacement, evaluatedOn } ]` — read by FND-LCM-006 and FND-LCM-009.

---

## 14. Repository layout (target)

```
copilot-Web/
├─ foundry-doctor/                    Go module (Doctor, Lint, Insights)
│  ├─ cmd/foundry-doctor/             commands (thin; no business logic)
│  ├─ extension/                      azd extension entry point
│  ├─ pkg/sdk/                        public rule SDK (additive changes)
│  ├─ internal/
│  │  ├─ (existing packages)
│  │  ├─ source/  lint/  fix/
│  │  └─ insights/{query,kql,render,advise}/
│  ├─ rules/
│  │  ├─ catalog/<group>/FND-*.yaml   the catalogue (all products)
│  │  ├─ packs/*.yaml                 generated
│  │  ├─ profiles/*.yaml              generated
│  │  └─ export/catalog.json          generated
│  ├─ exporters/psrule/               former foundry-rules generator
│  ├─ schemas/                        + insights-result, pack-v2
│  ├─ samples/                        + lint/ (good and bad apps per pack), insights/ (recorded query results)
│  └─ docs/
│     ├─ (user docs: lint.md, insights.md, packs.md, …)
│     └─ internal/                    phase hand-offs, reviews, spikes (moved out of user docs)
├─ retrieval-lab/                     Python package
│  ├─ src/retrieval_lab/  tests/  schemas/  templates/
├─ copilot-skills/                    GitHub Copilot skills
│  ├─ foundry-doctor/  foundry-preview-scan/  foundry-lint/  foundry-deploy-check/
│  ├─ foundry-runtime-check/  foundry-insights/  foundry-retrieval-lab/
└─ foundry-rules/                     pointer README, then generated PSRule output (ADR-031)
```

---

## 15. Testing and CI checks

| Check | Applies to | Requirement |
|---|---|---|
| Existing gate | Go | `scripts/claude/verify-phase.sh`: gofmt, vet, tests, race, staticcheck, govulncheck, build, catalogue check, secret scan |
| Rule fixtures | every new rule | positive, negative, skipped (and uncertain where possible) fixtures under `internal/rules/rulestest` or `samples/lint/<pack>/` |
| Data-access check | catalogue and code | `rulecatalog` fails if a rule's `dataAccess` is not allowed for its `product`, or a rule sits in a pack of another product; an import-graph test fails if the L-01 network-free set reaches a network client |
| KQL check | Insights | every query has the header, `aggregates: true`, no forbidden columns, parses with the KQL parser `[VERIFY: Go-usable KQL parser or a minimal syntax check]` |
| Recorded Insights tests | Insights | query results recorded as JSON fixtures; advisors and rules tested offline against them |
| Redaction tests | Lint, Insights, Retrieval Lab | planted secrets, prompts and document text never appear in any output format |
| Parity test | PRV pack | same findings as foundry-preview-scan on its fixtures |
| Exporter check | PSRule | regenerate, `verify.py`, fixture check on Ubuntu and Windows |
| Retrieval Lab | Python | pytest; metric functions tested against hand-computed examples (including graded NDCG); no network in unit tests |
| Skills | Copilot skills | structural check (frontmatter, name pattern, description length) and a scripted prompt check per skill |
| Performance | Lint | benchmark on a generated 5,000-file repository (L-08) |

False-positive budget: before a Lint rule ships at `warning` or above in `test`/`prod`, run it on at least three real or sample repositories; if more than 20% of its findings are false positives, ship it at `info` or improve the detector.

---

## 16. Non-functional requirements and permissions

| Area | Requirement |
|---|---|
| Platforms | Windows and Linux, amd64 and arm64 (as today). Retrieval Lab: any platform with Python 3.11+. |
| Determinism | Same input, same output order and fingerprints. LLM explanation stays opt-in and advisory. |
| Privacy | No secrets, prompts, completions or document content in Doctor, Lint or Insights output. Hashed, k-anonymous user data in Insights. Retrieval Lab content only in opt-in debug files. |
| Supply chain | Same release process: signed archives, SBOM, provenance. Retrieval Lab published with trusted publishing and pinned dependencies. |
| Offline | Lint fully offline. Doctor `--local` offline. Insights and Retrieval Lab `run` need network. |
| Accessibility | Console output readable without colour; HTML reports with headings, table headers and text alternatives for charts. |

| Product / command | Minimum Azure permissions |
|---|---|
| Lint | none |
| Doctor `--local` | none |
| Doctor `preflight`, `runtime`, live rules | as `docs/permissions-matrix.md`; new live rules add their permission rows there (Reader on resource groups, data-plane read roles for metadata) |
| Insights | Log Analytics Reader on the workspace (plus the privileged monitoring reader role if tables are protected `[VERIFY role name]`); Cost Management Reader for cost exports; Reader to discover resources |
| Retrieval Lab `run` | Search Index Data Reader on the index or knowledge base |
| Retrieval Lab `optimize --apply-to-dev` | Search Service Contributor and Search Index Data Contributor on the dev service only |

---

## 17. Milestones and acceptance criteria

| Milestone | Scope | Acceptance criteria |
|---|---|---|
| **M0 Consolidate** | Close doctor v1 gates (D-01); move internal docs to `docs/internal/`; catalogue schema fields (8.1) with defaults for existing rules (`product: doctor`, `dataAccess` from current inputs); generated packs and profiles with drift check; `rules.packs` honoured; config schema v2; exporter moved (10.7); ADR-030 (product line) and ADR-031 (exporter location) | `verify-phase.sh` green; all 108 rules have the new fields and a pack of their own product; L-01 network-free set split out of shared packages if needed; config v1 files still pass; PSRule exporter output byte-identical to current `foundry-rules` except paths; v1 hand-off complete |
| **M1 Lint engine + PRV** | `internal/source`, detectors (regex, call, structured, manifest, presence), inline suppressions, `lint`, `packs`, `init`; PRV pack | Parity with foundry-preview-scan; SARIF uploads in a sample repo; 5,000-file benchmark under 10 s; no network import reachable |
| **M2 Lint security and app** | `lint-security`, `lint-app`, `lint-observability`; `fix` with patch output; safe fixes | Redaction tests pass; false-positive budget met on three repos; `fix --apply` refused in CI without the flag |
| **M3 Lint agents, isolation, memory, publishing, pipeline, lifecycle, fit, retrieval-source** | AGT, ISO, HOST (code), MEM, PUB, PIPE, EVL, LCM (code), FIT, RET-001/005, IQ code rules; prompt and dataset detectors | Every rule has fixtures; `[VERIFY]` items resolved or the rule ships as `status: product-opinion` at info |
| **M4 Doctor new live rules** | LCM live, IQ-013..027 doctor rules, GW-007..011, NET-012..021, ISO-001/010, MEM-006, IDN-011/013/014, AGT-008/013, OPS-012/013/016/017, PIPE-006/009, SEC-017, HOST-011, RET-006 | Permissions matrix updated; transport allow-list ADRs; skipped/uncertain behaviour tested |
| **M5 Insights core** | query client, attribute map, `probe`, `query`, KQL catalogue, `render`, `report` | Recorded-result tests; KQL check; k-anonymity tests; manager report renders from recorded data |
| **M6 Insights checks and advisors** | `check` (TRC, HOST telemetry, FIT-007, IQ-020, ORP), `advise` (sizing, sessions, multiplexing, BFF), COST-005 | Advisors give the documented outputs on recorded fixtures; cost formulas unit-tested with price dates shown |
| **M7 Retrieval Lab** | package, `init`, `validate`, `run`, `compare`, `stale-labels`, `optimize --plan`, then `--run --apply-to-dev` | Metric tests; result file has no content; FND-RET-006 reads it; `apply-to-dev` refuses a service without the dev tag |
| **M8 Copilot Skills** | seven skills (10.6) | Structural checks pass; each skill's scripted prompt produces the documented output on a sample repo |
| **M9 Release** | docs, samples, demo runbook update, release `v0.2.0` | Install scripts verified on Windows and Linux; release artefacts signed; CHANGELOG lists products and packs |

Build order inside each milestone: catalogue entries first (with sources and `lastVerified`), then fixtures, then code, then docs.

---

## 18. Instructions for GitHub Copilot (add to `foundry-doctor/AGENTS.md`)

1. Read section 0 of this PRD, then `CLAUDE.md`, the applicable ADRs and the newest hand-off.
2. Work one milestone at a time. Write a plan that maps every acceptance criterion to code and tests before coding.
3. Add or change rules only through `rules/catalog/`. Regenerate packs, profiles, `docs/rule-catalog.md`, `rules/export/catalog.json` and the PSRule export; never hand-edit generated files.
4. Every rule needs sources with `lastVerified`. If a property, API version, limit or role is marked `[VERIFY]` and you cannot confirm it from a primary source, ship the rule as `status: product-opinion` at `info`, or do not ship it, and record the gap in the hand-off.
5. Respect data-access levels. Lint code must not import network clients. Insights queries must aggregate. Retrieval Lab result files must not contain content.
6. Never change Azure resources from Doctor, Lint or Insights. `fix` edits local files only with `--apply`. Retrieval Lab creates `exp-` indexes only with `--apply-to-dev`.
7. Keep business logic out of Cobra handlers. Reuse the findings, fingerprint, suppression, baseline, report and exit-code packages; do not create parallel ones.
8. Run `scripts/claude/verify-phase.sh` and the new checks in section 15 before declaring a milestone done. Write the hand-off from the template.
9. Record any deviation from this PRD as an ADR (ADR-030 onwards). Do not reinterpret requirements silently.

---

## 19. Risks and open questions

| Risk or question | Mitigation or owner decision needed |
|---|---|
| Regex/call detectors are noisy across five languages | False-positive budget (section 15); ship noisy rules at `info`; ADR for tree-sitter if needed |
| Telemetry attribute names change | Attribute map plus `insights probe`; queries never hard-code names |
| Hosted-agent resource metrics may not be exposed | HOST-004/005 and the sizing advisor fall back to configuration review and say so |
| Several Foundry features are preview and move quickly (memory, toolbox search, harness agents, knowledge base sources) | `previewSubject` cap at warning; `compatibility` ranges; `lastVerified` review every 90 days (Doctor rule-catalogue check warns on stale dates) |
| Teams/M365 private publishing property names unverified | PUB-001/002 ship only after verification |
| Gateway resource type migration details unverified | GW-010 ships only after verification |
| Retrieval Lab reads content | Separate package, opt-in debug output, result file without content, documented data handling |
| Scope is large | Products and packs ship independently; M1 to M3 deliver value without Azure access |
| Naming | "Foundry Doctor" is a community tool, not Microsoft first-party; keep the existing README disclaimer on every product |
| Open: keep `foundry-rules/` as generated output or remove it | ADR-031 |
| Open: ship Retrieval Lab inside this monorepo or its own repository | Owner decision before M7 |
| Open: Terraform support beyond text checks | Owner decision; out of scope for this PRD |

---

## 20. Sources

Repository sources (read on 20 December 2026 from the uploaded archive):

- `foundry-doctor/README.md`, `CLAUDE.md`, `AGENTS.md`, `CHANGELOG.md`
- `foundry-doctor/docs/requirements/Foundry_Doctor_Implementation_PRD.md`
- `foundry-doctor/docs/{assess,graph,cost,iq-gateway,runtime,preflight,llm,annotate,configuration}.md`
- `foundry-doctor/docs/overlap-analysis.md`, `docs/development/v1-audit.md`, `docs/decisions/ADR-019`, `ADR-022`, `ADR-023`, `ADR-028`, `docs/development/hand-offs/phase-9.md`
- `foundry-doctor/rules/catalog/`, `rules/packs/foundry-core.yaml`, `rules/profiles/`, `schemas/config.schema.json`, `schemas/report.schema.json`, `pkg/sdk/sdk.go`, `internal/findings/findings.go`
- `foundry-rules/README.md`, `docs/rule-index.md`, `docs/not-evaluated.md`, `ps-rule.yaml`, `baselines/`
- Foundry Kit PRD v1.0 (`foundry-kit-PRD.md`, 20 December 2026) for the Kit rule list, dashboards and Microsoft Learn facts; its sources list remains valid for those facts and must be re-verified when each rule is implemented.

Microsoft Learn facts used in rules (hosted agent sessions, costs, toolbox, skills, memory, network, gateway token metrics, monitoring thresholds, preview-feature setting) are listed with their URLs in the Foundry Kit PRD v1.0 section 19; copy each URL and verification date into the rule's `sources` when the rule is added.

---

## 21. Glossary

| Term | Meaning |
|---|---|
| Pack | Named set of rules a user enables in configuration |
| Profile | `dev`, `test` or `prod`; sets each rule's severity |
| Data-access level | L0–L4 classification of what a rule or command may read |
| Platform-basis rule | Rule grounded in a platform requirement; `error` in every profile |
| Product-opinion rule | Rule grounded in recommended practice rather than a hard platform requirement |
| Skipped / uncertain | Outcomes that are never counted as passed |
| BFF | Backend for frontend: a service that owns user-to-session mapping, pooling, rate limits and per-user telemetry |
| Multiplexing | Serving many users from a bounded pool of hosted-agent sessions |
| Golden set | Labelled queries and relevant documents used to measure retrieval quality |
| k-anonymity | Hiding any group with fewer than k distinct users |
