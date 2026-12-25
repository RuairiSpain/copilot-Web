# AutoML preparation and hierarchy reconciliation

Azure training runs as one pipeline that prepares the data, fits a model for each KPI, reconciles
the forecasts and applies the quality gates. See [deployment.md](deployment.md#9-train-and-release-a-model). The
commands below run single steps by hand, for investigation; the pipeline does not need them.

## Choose a strategy

| Strategy | `training_level` | Models are fitted for | Other levels |
|---|---|---|---|
| Bottom-up (default) | `L4` | Customers | Summed |
| Middle-out | `L3` or `L2` | Profit centres or lines of service | Split downwards, summed upwards |
| Top-down | `L1` | The firm | Split downwards |

The operation `compare` fits each additive KPI at all four levels with data up to the cutoff and
scores every strategy on the same later months, customers and baselines. It writes
`strategy_comparison.parquet`, prints the errors and recommends a strategy for each KPI. Another
strategy must beat bottom-up by more than 1% to be recommended. It registers no model.

To adopt a result, change `training_level` for that KPI in `config/forecasting.yaml` through a pull
request, build the image and train again. Utilisation and DebtorDays always use customer level,
because their parents need customer weights.

## Prepare one KPI at one hierarchy level

Run trusted intake as described in [operations](operations.md). Then, for example,
prepare Revenue at customer level from the **published** training and validation
Parquet files (never the source workbook or evaluator store):

```bash
pwc-kpi-forecast prepare-automl-data \
  --train data/published/synthetic-v001/processed/train.mltable/train.parquet \
  --validation data/published/synthetic-v001/processed/validation.mltable/validation.parquet \
  --kpi Revenue --level L4 --output data/published/synthetic-v001/automl-revenue-l4
```

The output contains separate `train/` and `validation/` MLTable folders. It
selects one KPI and level, limits dates to the supplied FY2022–FY2024 and FY2025
partitions, checks keys and fiscal features, and keeps only time, node, known
calendar features and the target. It deliberately excludes budgets: their
availability at each forecast origin cannot be established from the present
workbook. A validation node absent from training causes an explicit error. If those
nodes have an agreed fallback, `--unseen-validation-nodes exclude` leaves them out and
lists them in `excluded_validation_nodes.json`, which must feed the fallback and the
coverage report. The command refuses to overwrite an output
directory. A failed write can leave a partial directory; quarantine it and use
a new version rather than treating it as a valid asset.

Once an approved operator has independently verified the contents and access
boundary, the complete folders can be registered as separate, versioned MLTable
assets in the intended Azure ML workspace. Registration and provisioning require
Azure CLI/ML extension, correct authentication and permissions; no credentials
or workspaces are configured by this repository.

## Generate a standard AutoML job specification

After registering those exact two KPI/level-specific assets:

```bash
pwc-kpi-forecast build-automl-job \
  --kpi Revenue --level L4 \
  --train-name revenue-l4-train --train-version 1 \
  --validation-name revenue-l4-validation --validation-version 1 \
  --compute training-cluster --experiment revenue-l4 \
  --timeout-minutes 120 --trial-timeout-minutes 30 \
  --max-trials 10 --max-concurrent-trials 2 \
  --output revenue-l4-job.yaml
```

The resulting YAML follows the documented
[Azure ML forecasting-job shape](https://learn.microsoft.com/en-us/azure/machine-learning/reference-automated-ml-forecasting?view=azureml-api-2)
with explicit asset versions, one target, node IDs, a monthly frequency and job
limits. Inspect it and verify workspace, identity, network, asset lineage and
model governance before any submission. Asset names in the command are references,
not proof that the registered data has the advertised provenance or is inaccessible
to unauthorized users. Use independently verified, access-controlled storage and
record the submitted job and dataset versions.

The generated job is **standard AutoML forecasting**, not Microsoft's HTS
pipeline, and does not implement hierarchy allocation or model promotion. Azure
ML service-side schema/compatibility and actual training have not been verified
here. It uses the chronological FY2025 validation asset for model selection;
rolling-origin selection, FY2026 evaluation and the FY2027 holdout are part of the
Azure pipeline instead. Any later refit needs its own approved as-of dataset and version.

## Reconcile customer-level predictions

`reconcile-forecasts` accepts Parquet datasets:

- Forecasts: `node_id`, `kpi`, `month_start`, timezone-aware `forecast_origin`,
  and `forecast`, with one row per eligible customer, KPI, month and origin.
- Available hours: `node_id`, `month_start`, `forecast_origin`, and
  `available_hours`, with one positive forecast per customer/month/origin.
- Hierarchy: `node_id`, `parent_node_id`, and `level` (`L1`–`L4`). Supply the
  effective eligible hierarchy applicable to the forecasts.

```bash
pwc-kpi-forecast reconcile-forecasts \
  --forecasts customer-forecasts.parquet \
  --available-hours available-hours.parquet \
  --hierarchy hierarchy.parquet \
  --output reconciled-forecasts.parquet
```

It outputs all four levels for the six KPIs and preserves each origin. Additive
KPIs are summed; parent Utilisation is total chargeable hours / available hours,
and parent DebtorDays is revenue-weighted. Customer utilisation must agree with
its chargeable/available hours. Missing customers/KPIs/weights, invalid
hierarchies, negative revenue weights, and zero parent revenue fail rather than
producing a partial or undefined aggregate. A zero-revenue customer contributes
no weight to a positive-revenue parent.

Independently trained models rarely satisfy those defaults exactly. These options relax
them and should be used only once agreed with the business. All except the tolerance log
how many rows were affected:

| Option | Effect |
|---|---|
| `--utilisation-tolerance <value>` | Largest accepted difference from chargeable / available hours |
| `--utilisation derive` | Replace customer utilisation with chargeable / available hours |
| `--negative-revenue zero_weight` | Give negative-revenue customers no DebtorDays weight; Revenue is unchanged |
| `--undefined-debtor-days null` | Output a missing DebtorDays where no revenue weight exists |

The command does not create forecasts
or forecast AvailableHours, implement churn selection, write to Fabric, or protect
the output with cloud RBAC/WORM storage.
