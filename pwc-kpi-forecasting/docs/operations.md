# Operate the solution

For the first deployment see [deployment.md](deployment.md). Commands for local use are at the
[end of this page](#local-commands).

## The four Fabric pipelines

| Pipeline | Runs | What it does |
|---|---|---|
| `KpiWeekly` | Every `fabric.inference_interval_days` (7) | Load sources, forecast all KPIs and levels, detect anomalies, send emails |
| `KpiDelivery` | Hourly | Send retries, confirm results, warn administrators, check that forecasts are recent |
| `KpiRetention` | Daily | Delete what is older than its retention period |
| `KpiDeadLetters` | Only by hand | List, retry or discard failed emails |

If scoring fails, anomaly detection still runs: it compares new actuals with older forecasts. Every
failed pipeline emails the administrators, at most once per `notifications.cooldown_hours`. If no
job reads the certificate for three hours, Azure alerts independently of Fabric.

**Repeat a failed run.** Run `KpiWeekly` with an empty `run_id`. Use the same `run_id` only after a
timeout: it then rejoins the Azure ML run that is still going.

## Source data

Two Delta tables in `KpiLakehouse`, named by `fabric.source_observations_table` and
`fabric.source_hierarchy_table`:

- Observations: `node_id`, `kpi`, `month_start`, `actual_value`, `budget_value`, `budget_fy_total`.
  `fabric.source_columns` maps other names. Open months have a budget and an empty actual.
- Hierarchy: the columns of the workbook's Hierarchy sheet.

Each run copies both into a new load that is never changed. The load is rejected when the source is
older than `fabric.source_max_age_hours` or fails the checks on keys, hierarchy, closed months and
reconciliation. The previous data then stays in use, and the reason is recorded.

## Anomalies and emails

A closed month is compared with the latest forecast that was **committed before the actual was
known**. There are two kinds of threshold:

- `notifications.anomaly_thresholds`: one percentage per KPI and level for the whole organisation.
  These anomalies appear in the dashboards. The values are proposals that need approval.
- Personal thresholds, which users set in the portal for their favourite KPI and organisation unit.
  Only these send an email.

An email contains actual, expected, difference, percentage and the user's own alert settings. With
`email_template_mode: minimal` it contains no figures, only a link; the table needs
`financial_email_approved`. The optional language model writes a short introduction. It gets rounded
percentages and no names. Text with new numbers, links or markup is discarded, and fixed text is used.

| State | Meaning |
|---|---|
| Queued, temporary failure | Waiting. Repeated up to `max_attempts` with growing delays |
| Submitted | The provider accepted the send operation; recipient delivery is not confirmed |
| Reconciliation required | Delivery remains unconfirmed; retained without automatic resend or resolution |
| Suppressed | The person lost access or was deactivated before sending |
| Dead letter | All attempts failed, or the address was refused |
| Discarded | An administrator gave up. The missed notification stays in the log |

Administrators are emailed when the combined dead-letter and reconciliation backlog exceeds
`dlq_count_threshold`, or its oldest item reaches `dlq_oldest_age_minutes`. The count also
includes accepted and submitted records awaiting escalation after 24 hours. This email uses the
same provider and is not an independent failure alert; an independent Fabric pipeline-failure
monitor is not implemented.

The operator-only *Dead letters* page lists unconfirmed submissions and their provider operation
IDs, with navigation to later reconciliation pages. This is a live list, not a snapshot; restart
at the first page to see newly added earlier entries. The displayed address is the user's current
address, not a recorded submitted recipient.
The system has no verified recipient-delivery reports or evidence-backed resolution workflow:
do not treat submission as delivery or retry an ambiguous submission. Preserve externally obtained
provider evidence for future investigation; neither submitted nor reconciliation records are
purged by notification retention. A missing provider operation does not prove that the original
send did not occur and is escalated without resending. Provider-operation polling is bounded and
rotates between unknown and accepted operations using FIFO tickets within each state. New entries
and poll attempts join the tail. It may defer
items to a later run; no recipient-delivery status can be obtained from that polling. Each
confirmation pass escalates at most 1,000 aged submissions oldest first, with the remainder
included in alerts but not listed individually until escalated. Aged accepted operations are also
alerted but are not individually listed until escalated. An arrival rate above processing capacity
can delay that listing indefinitely. Concurrent couriers can poll the same operation. Progress
requires recurring courier runs with time to poll, functioning SQL, and a finite backlog of legacy
unticketed records; each pass tickets at most 1,000 such records.
Stop older couriers before applying the updated SQL schema and deploying the new courier; mixed
versions can bypass ticket assignment. Apply the schema before starting the new version.
Any future resolution needs authenticated provider delivery evidence, correlation to the
immutable submitted recipient and operation, an auditable operator decision, and deployed
end-to-end validation. None of these is currently provided by this workflow.

**Retry or discard.** Use the page *Dead letters* in the portal (role `Kpi.Operator`), or run
`KpiDeadLetters` with `action` (`list`, `retry` or `discard`), `reason`, `requested_by` and, if you
want to choose, `notification_ids`. Retried emails leave with the next `KpiDelivery` run.

## Dashboards

The portal shows actuals, forecasts and budget over time for one KPI and organisation unit, with
buttons to go **up** to the parent or **down** to a chosen child. Anomalies are listed beside the
chart with an explanation. It is a web app and not a Power BI report, because Power BI has no such
navigation and does not let viewers save personal thresholds. You can still build Power BI reports
on the same tables.

- A person who signs in for the first time sees nothing until an access administrator activates them
  and adds them to an access role: a list of organisation units and KPIs. A unit includes everything
  below it, never its parent.
- The server checks access for every request, and again before each email.
- **Deactivate leavers in the portal.** Entra ID blocks their sign-in, but not emails to them.

## Retention

`retention.source_days`, `forecast_days`, `notification_days` and `audit_days` are set for each
environment. Nothing is deleted until `archive_policy_verified` is approved and the legal hold
table (columns `scope`: `load`, `run` or `all`; `id`; `active`) can be read. The newest data and
everything an open notification refers to are kept. Fabric tables are append-only by configuration,
which an administrator can change; the Azure archive container is the immutable copy.

## Local commands

### Environment validation

From `pwc-kpi-forecasting/` with the project environment activated:

```bash
pwc-kpi-forecast validate-environment --config config/environments/dev.yaml
pwc-kpi-forecast export-notebook-parameters --config config/environments/dev.yaml
pwc-kpi-forecast validate-environment --config config/environments/prod.yaml --for-activation
```

The final command is expected to **fail** until activation prerequisites are
populated. The first two only validate/export nonsecret configuration; they do not
start jobs, connect to Fabric or enforce cloud permissions. `fabric/deploy.py` writes the
settings to the Fabric variable library `KpiSettings`, where the notebooks read them. To see the
result without deploying: `python fabric/deploy.py --environment dev --render <new folder>`.

Use an environment-specific dotenv file:

```bash
cp .env.dev.example .env.dev
pwc-kpi-forecast validate-environment \
  --config config/environments/dev.yaml \
  --env-file .env.dev
```

For Stage or Prod, copy `.env.stage.example` or `.env.prod.example` and populate
values through an approved secret/configuration mechanism. `.env.dev`,
`.env.stage`, `.env.prod` and `.env` are ignored by Git; `.env.*.example` files
are templates and must not contain real tenant IDs or secrets.

Variable names are:

```text
PWC_<ENV>_<SECTION>_<FIELD>
```

For example:

```text
PWC_PROD_AZURE_WORKSPACE_NAME
PWC_PROD_FABRIC_INFERENCE_INTERVAL_DAYS
PWC_PROD_RETENTION_FORECAST_DAYS
PWC_PROD_NOTIFICATIONS_DLQ_COUNT_THRESHOLD
```

The inference interval defaults to seven days. It is not the monthly observation
frequency or the source's last-closed-month watermark. A separate monthly forecast
schedule is rejected to avoid competing orchestrators.

Overrides are applied to the YAML and then validated. Loading fails when:

- a `PWC_<ENV>_*` name for the selected environment is not a known setting;
- an env file contains another environment's settings or repeats a name;
- `PWC_<ENV>_ENVIRONMENT` does not match the selected YAML;
- a variable tries to change an approval. Readiness assertions, archive-policy
  verification, financial-email approval, promotion switches, required approvals,
  acceptance tolerance and bias limits must be changed in the YAML through a
  reviewed pull request.

Blank values are ignored. Error messages name the setting but never its value.

Dev also accepts these short names. Stage and Prod reject them:
`EMAIL_TEMPLATE_MODE`, `INFERENCE_INTERVAL_DAYS`, `FORECAST_RETENTION_DAYS`,
`SOURCE_RETENTION_DAYS`, `NOTIFICATION_RETENTION_DAYS`, `AUDIT_RETENTION_DAYS`,
`DLQ_COUNT_THRESHOLD`, and `DLQ_OLDEST_AGE_MINUTES`.
Changing retention configuration cannot reduce a locked archive's retention.

### Trusted intake only

The source workbook and evaluator store must be inaccessible to trainers. Run the
following only as trusted intake using fresh versioned output locations:

```bash
pwc-kpi-forecast ingest \
  --workbook "data/raw/PwC KPI Synthetic Data.xlsx" \
  --data-root data/published/synthetic-v001 \
  --restricted-root data/evaluator/synthetic-v001
```

This synthetic local example does not provision storage isolation. In Stage/Prod,
separate storage and data-plane roles must establish the boundary. Do not submit
the original workbook or the intake filesystem to AutoML.

Each published training partition is a self-contained MLTable directory containing
`MLTable` and its Parquet file. Upload/register the entire directory. Hierarchy and
KPI metadata are separate Parquet files. Full SDK/registered-asset integration
remains an acceptance gate.

Intake validates all partition date ranges and refuses populated publication roots
or an existing truth output. Files are staged and renamed to `processed/` only when
all are written. A failed write removes the staging directory and the new truth file,
so the same command can be rerun. A killed process or lost host can still leave a
hidden `.processed-*` directory or a truth file, which must be removed first. This is
a local rename, not an atomic publication across cloud stores.

The evaluator root must be owned by the intake user with mode `0700`. An existing root
that is open to others is refused before the workbook is read (`chmod 700 <root>`).

Reconciliation tolerates source rounding to two decimals (`0.01`) by default. If a KPI is
rounded differently, set its `rounding_unit` in `config/forecasting.yaml` (for example
`1` for whole euros, or `0.0001` to check Utilisation more tightly) and pass `--forecasting-config config/forecasting.yaml`.
Do not raise it to hide real differences. These cases fail by design and need a source
correction: chargeable hours above available hours, chargeable hours with zero
utilisation, and negative revenue used as a DebtorDays weight.

Failed commands print one line with the error type and location, without source values,
and exit with code 1. `--debug` before the command shows the full traceback, which can
contain financial data; do not use it in shared logs.

Passing tests and approval flags are not an enterprise-readiness assessment. The tests in
[security-permissions.md](security-permissions.md#required-negative-tests) remain required.
