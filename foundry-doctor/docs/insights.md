# Foundry Insights

Foundry Insights answers what production costs, how fast it is and where it is slow (Suite PRD 10.4). It reads aggregated
query results only (data-access level L3) and deploys nothing.

```
foundry-doctor insights probe                         # which mapped telemetry attributes appear
foundry-doctor insights query --list | query KQL-LAT-001 --format json
foundry-doctor insights check --idle-timeout 30 --vcpu 1 --memory-gib 2
foundry-doctor insights render --target workbook|grafana|kql --out infra/dashboards/
foundry-doctor insights report --audience manager|finops|sre|developer --out report.html
foundry-doctor insights advise sizing|sessions|multiplexing|bff [--agent <name>]
```

Every command accepts `--recorded <dir>` to replay recorded results (see `samples/insights/recorded`).

## Configuration

```yaml
version: 2
insights:
  workspaceId: <log-analytics-workspace-guid>
  timeRange: P7D
  userHash:
    saltEnv: FOUNDRY_INSIGHTS_SALT
  kAnonymity: 5
  prices: .foundry-doctor/prices.yaml     # optional; no prices ship by default
  attributes: default                      # or a path to your own attribute map
```

## Privacy model

- Queries come only from the embedded catalogue (`internal/insights/kql/queries`). The Azure transport sends a query only
  when it is an exact rendering of a shipped template (`kql.Verify`); anything else is refused before a token is requested.
- Every query summarises, reads telemetry properties by key only, and caps rows. A static check enforces this.
- The attribute map refuses message-content attributes (prompts, completions, tool arguments and results).
- User IDs are hashed in KQL with a per-run key, `HMAC-SHA256(salt, workspace + timeRange + reportId)`. The salt is read
  from the environment, never stored and never sent; the run key appears in query text (and so in `LAQueryLogs`) but
  only links hashes inside one run. Trends over time therefore use counts, not per-user series.
- Groups with fewer than `kAnonymity` distinct users are hidden in KQL and again after the query.

## Rules

`check` evaluates TRC-001..008, HOST-001/002/004/005/008, IQ-020 and COST-005 from telemetry. FIT-007 and ORP-001..004
need gateway logs or a resource inventory, which this release does not read; they are reported as skipped with the
missing capability, never as passed. Telemetry rules are capped at warning in `dev`.

## Costs

Costs are estimates. No list prices ship: set `insights.prices` to a dated table
(`lastVerified`, `currency`, per-1M-token model prices, `hosted.vcpuHour`, `hosted.gibHour`). Without it, advisors report
vCPU-hours and GiB-hours instead of money.

## Verification status

The Log Analytics query endpoint and audience were read from Microsoft Learn on 2026-12-20. The OpenTelemetry attribute
names, workspace column names, Azure Workbook JSON shape and the `Microsoft.Insights/workbooks` ARM wrapper are
[VERIFY]: run `insights probe` against live telemetry and review the rendered files before deploying.
