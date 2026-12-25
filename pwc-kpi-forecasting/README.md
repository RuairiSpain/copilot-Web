# PwC KPI hierarchical forecasting

Forecasts six financial KPIs for a firm, its lines of service, profit centres and customers, with
Azure ML AutoML and correct aggregation at every level.

| Part | Where | Status |
|---|---|---|
| Azure infrastructure: networking, identities, encryption, monitoring, email, portal hosting | `infra/` | Compiles; not deployed |
| MLOps: image, training, strategy comparison, evaluation, release, scoring | `src/`, `Dockerfile` | Tested offline; not run in Azure |
| Fabric: source loading, scoring, anomaly detection, emails, dead letters, retention | `fabric/`, `src/pwc_kpi_forecasting/operations/` | Tested with local Spark and SQL Server; not run in Fabric |
| Dashboards, thresholds and access rights | `src/pwc_kpi_forecasting/portal/`, `Dockerfile.portal` | Tested in a browser with synthetic data; not deployed |
| Deployment and release workflows | `.github/workflows/pwc-kpi-*.yml` | Linted; not run |

**To deploy, follow [docs/deployment.md](docs/deployment.md).** A Fabric capacity and
workspaces must already exist. Daily use is described in [docs/operations.md](docs/operations.md).

The original workbook is not included. Do not add real workbook data, customer identifiers or
holdout truth to Git.

## Local setup

```bash
cd pwc-kpi-forecasting
python -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.lock
python -m pip install --no-deps --no-build-isolation -e .
pytest
```

`requirements-dev.lock` pins every dependency by hash and is what CI installs and audits.
The other locks are for the pipeline image (`runtime`), the portal image (`portal`), the Fabric
deployment (`fabric`) and the Spark tests (`spark`). After changing dependencies in
`pyproject.toml`, regenerate all of them and review the difference:

```bash
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 \
  --generate-hashes -o requirements-dev.lock
uv pip compile pyproject.toml --extra dev --extra spark --universal --python-version 3.11 \
  --generate-hashes -o requirements-spark.lock
while read -r extra lock; do
  uv pip compile pyproject.toml --extra "$extra" --python-version 3.12 \
    --python-platform x86_64-manylinux_2_28 --only-binary :all: --generate-hashes \
    -o "requirements-$lock.lock"
done <<'EOF'
image runtime
portal portal
fabric fabric
EOF
```

Tests that need SQL Server, Spark or `fabric-cicd` are skipped without them. CI runs all of them:
see the jobs `operations` and `fabric` in `.github/workflows/pwc-kpi-forecasting.yml`.

### Synthetic workbook

Generate a deterministic synthetic replacement (this command refuses to overwrite a file):

```bash
pwc-kpi-forecast generate-synthetic --output "data/raw/PwC KPI Synthetic Data.xlsx"
pwc-kpi-forecast ingest --workbook "data/raw/PwC KPI Synthetic Data.xlsx" \
  --data-root data/published/synthetic-v001 \
  --restricted-root data/evaluator/synthetic-v001
```

The generated workbook contains all seven required worksheets and 1,056 nodes: one firm,
five lines of service, 50 profit centres and 1,000 customers, with six KPIs at each node.
All series are active throughout the period; counts and benchmark accuracy therefore differ
from the supplied workbook. Values are synthetic, deterministically generated and reconciled;
the FY2026 benchmark table from the original workbook is **not** a benchmark for this data.
Score actuals after November 2026 are blank and the corresponding truth is in the holdout
sheet. Generation is repeatable and the workbook is ignored by Git.

The source workbook itself **contains the holdout**. Treat it as restricted and never give
it to a training identity, upload it to a training-accessible asset or include it in a
training artifact. After ingestion, enforce separate storage and permissions for processed
training data and the restricted holdout; local directories alone are not access controls.

Convert the workbook with:

```bash
pwc-kpi-forecast ingest \
  --workbook "data/raw/PwC KPI AutoML POC Data.xlsx" \
  --data-root data/published/workbook-v001 \
  --restricted-root data/evaluator/workbook-v001
```

The command requires the seven named worksheets from the plan. It validates input columns,
the hierarchy, monthly dates, the training cutoff, and utilisation values before writing
Parquet. Training, validation, test, score, hierarchy, and KPI metadata assets are written
under the publication root's `processed/` directory; the `FY2027 Holdout Truth` is
written only under the explicitly supplied, disjoint evaluator root. Intake is a
trusted operation, never a training job. Each forecasting partition is a self-contained
MLTable directory containing its Parquet file. Use new versioned output locations;
existing published files are not overwritten. Everything under `data/` is ignored by Git.

Only the published columns are copied: extra Hierarchy or KPI Metadata columns are dropped
with a warning, and extra observation columns fail the run. The evaluator root is created
owner-only (`0700`, truth file `0600`); an existing root that is open to other users is
refused. See [operations](docs/operations.md#trusted-intake-only) for rounding and failures.

## Data rules

Short series are reported as warnings rather than silently padded. Unknown customer
termination dates are not inferred. Zero-utilisation rows with positive chargeable hours
fail explicitly because available hours cannot be recovered; zero-weight-only groups produce
an undefined weighted KPI rather than a fabricated zero.

## Environment settings

`config/environments/dev.yaml`, `stage.yaml`, and `prod.yaml` list proposed settings for
Azure resources, private networking, data assets, AutoML, GitHub OIDC, model governance
and operational workflows. The YAMLs are consumed by `validate-environment` and `export-notebook-parameters`;
the forecasting, governance and network values are also used inside Azure ML jobs. They are not
Bicep parameters: the `settings` output of `infra/main.bicep` supplies the `null` resource values. New settings include the weekly
inference interval, retention policy, email template mode, retry/DLQ limits and readiness
prerequisites. `null` values remain unapproved deployment inputs. Validation with
`--for-activation` fails until required settings and approval assertions are present;
an independent release must verify those assertions against actual cloud evidence.
Environment-specific `.env.dev.example`, `.env.stage.example`, and `.env.prod.example`
templates are available. Copy the required template to `.env.dev`, `.env.stage`, or
`.env.prod`, then pass `--env-file` to the CLI. Process environment variables override
dotenv values, and blank values are ignored. Names use `PWC_<ENV>_<SECTION>_<FIELD>`;
unknown names fail. Approvals can only be recorded in the reviewed YAML, not by variables.
Flags do not enforce cloud security. Keep credentials and secrets out of these files.

See [deployment](docs/deployment.md), [local commands and safeguards](docs/operations.md),
[AutoML and reconciliation](docs/automl-and-reconciliation.md) and
[security tests](docs/security-permissions.md).
