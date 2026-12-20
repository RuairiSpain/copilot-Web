# Foundry Lint

Foundry Lint checks application code, agents, prompts, skills, datasets and pipelines (Suite PRD 10.3). It reads only
your repository: no network, no credentials (data-access level L0). A unit test fails the build if a network package
becomes reachable from the Lint path (`internal/lint` `TestNoNetworkImports`).

```
foundry-doctor lint                         # default packs: lint-preview, lint-security, lint-app
foundry-doctor lint --changed               # files changed against the merge base; repository checks still run
foundry-doctor lint --packs lint-agents,lint-isolation --profile prod --format sarif --out lint.sarif
foundry-doctor fix --out fix.patch          # mechanical fixes as a patch; --apply edits files after showing it
foundry-doctor packs list | show <pack> | enable <pack> | disable <pack>
foundry-doctor init                         # detects the project shape and writes .foundry-doctor/config.yaml
```

Exit codes, baselines, suppression files, `--fail-on`, `--min-severity`, `--strict` and the report formats are those of
`doctor`.

## How rules work

Every Lint rule is catalogue data: its `detector` block (in `rules/catalog/<group>/FND-*.yaml`) holds the patterns, so
they are reviewable and exportable. Detector kinds (`internal/lint/detect`):

| Kind | Reads | Notes |
|---|---|---|
| `regex` | text files of the listed languages | `near` (context within N lines, optionally `before` only), `negative` (line, near or file scope), `minPerFile` |
| `call` | code | a call name and its argument text up to the closing parenthesis; `argsMatch` / `argsAbsent` |
| `structured` | YAML and JSON | dotted `query` with `*`; `match`, `absent`, `missingKey`, `maxItems`, `scope` + `scopeMatch` |
| `manifest` | requirements.txt, pyproject.toml, package.json, .csproj, pom.xml, go.mod | package name patterns, `prerelease` |
| `presence` | the whole repository | a required file or content; needs a `when` condition |
| `prompt` | prompt files, SKILL.md | length (characters / 4), dynamic content in the first 3 lines, required sections, SKILL.md front matter |
| `dataset` | .jsonl and .csv | schema, duplicates, rows per group, adversarial rows, staleness. Prints counts and row numbers only |

A rule whose files or `when` condition are absent reports a `not-applicable` skip. Code rules skip test paths.

## Inline suppressions

```python
client = AzureOpenAI(azure_endpoint=ep)  # foundry-doctor: ignore FND-APP-004 reason="SDK default is fine here" owner="team-a" expires=2027-03-31
```

A comment suppresses the named rules on its own line and the next line. Without a reason, owner or expiry it is a warning
finding (`FND-SYS-INLINE-SUPPRESSION-INVALID`) and suppresses nothing. After its expiry it is an error finding.

## Fingerprints

A Lint finding's fingerprint is the rule, the file, a hash of the normalised matched text (whitespace collapsed,
secret-like literals replaced by a length class) and an occurrence index, so moving code keeps baselines valid and two
identical matches stay distinct (Suite PRD L-04).

## Fixes

`fix` builds a patch from rules whose `fixClass` is `safe` or `suggested` and whose detector declares a line-level fix.
It never edits generated files or files outside the repository, refuses files with uncommitted changes unless `--force`,
and refuses `--apply --yes` when `CI=true` unless `--allow-ci-apply`. It never changes Azure.

## Severity and evidence quality

Rules are product opinion unless their notes say otherwise. Rules whose platform facts were not read from a primary
source in this release are marked UNVERIFIED in their notes and ship at info (Suite PRD 18.4); the notes give the target
severity. See `docs/development/lint-false-positive-survey.md` for the false-positive survey behind the current
patterns.

## Performance

`BenchmarkLint5000` (5,000 files, every Lint pack) took 9.1 s on a 2-vCPU sandbox. The target is under 10 s on a 4-core
runner (L-08); CI does not run the benchmark. Regular expressions are RE2 (linear time) and files over
`lint.maxFileBytes` (default 1 MiB) are skipped and listed, which bounds per-file work; there is no separate per-file
timer.
