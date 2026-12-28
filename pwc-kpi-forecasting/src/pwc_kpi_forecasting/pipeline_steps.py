"""Steps that run inside Azure ML jobs: intake, prepare, finalise, holdout and release.

Every step exchanges folders, so the same code runs locally in tests and in the cloud.
Messages printed here contain counts and aggregate metrics only, never customer rows.
"""

import hashlib
import json
import logging
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from pwc_kpi_forecasting import automl_predict
from pwc_kpi_forecasting.config import ForecastConfig
from pwc_kpi_forecasting.environment import EnvironmentConfig
from pwc_kpi_forecasting.evaluation import baseline_acceptance, bias, rmse, wape
from pwc_kpi_forecasting.hierarchical_forecast import reconcile_customer_forecasts
from pwc_kpi_forecasting.ingestion import PUBLISHED_PARTITIONS, ingest_workbook
from pwc_kpi_forecasting.outputs import (
    FY_PROJECTION_COLUMNS,
    MODEL_EVALUATION_COLUMNS,
    MONTHLY_FORECAST_COLUMNS,
)
from pwc_kpi_forecasting.reconciliation import top_down_allocate
from pwc_kpi_forecasting.schema import ADDITIVE_KPIS, ALL_KPIS
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook
from pwc_kpi_forecasting.validation import (
    raise_on_errors,
    validate_hierarchy,
    validate_observation_hierarchy,
    validate_observations,
)

LOGGER = logging.getLogger(__name__)
KEYS = ["node_id", "kpi", "month_start"]
CLASSIFICATIONS = ("synthetic", "approved")
ALLOWED_CLASSIFICATIONS = {
    "dev": {"synthetic"},
    "stage": {"synthetic", "approved"},
    "prod": {"approved"},
}
KPIS = tuple(sorted(ALL_KPIS))
LEVELS = ("L1", "L2", "L3", "L4")
STRATEGIES = {
    "L4": "bottom_up",
    "L3": "middle_out_profit_centre",
    "L2": "middle_out_line_of_service",
    "L1": "top_down",
}
# One model per additive KPI and level, for example Revenue-L3.
COMPARISON_MODELS = tuple(f"{kpi}-{level}" for kpi in sorted(ADDITIVE_KPIS) for level in LEVELS)
# A more complex strategy must win by more than this share to replace bottom-up.
COMPARISON_MARGIN = 0.01
MANIFEST = "manifest.json"
# Zero hours with zero utilisation still needs a positive denominator to reconcile.
MINIMUM_AVAILABLE_HOURS = 1e-6
MINIMUM_UTILISATION = 0.01


class StepError(ValueError):
    """A failure whose message never quotes data, so it is safe in job logs."""


class GateFailure(StepError):
    """Raised after the evidence is written, so a rejected model is never registered."""


def _write_json(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, indent=2, sort_keys=True), encoding="utf-8")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _require_empty(directory: Path) -> Path:
    """Azure ML creates output folders itself, so only existing content is a conflict."""
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise FileExistsError("Output location already has content; use a new version")
    return directory


def _month(value: str | pd.Timestamp) -> pd.Timestamp:
    month = pd.Timestamp(value)
    if month.tzinfo is not None or month != month.normalize().replace(day=1):
        raise StepError("Cutoff must be the first day of a month")
    return month


def require_classification(classification: str, environment: str) -> None:
    if classification not in ALLOWED_CLASSIFICATIONS[environment]:
        raise StepError(f"{environment} does not accept {classification} data or models")


# --------------------------------------------------------------------------- intake


def intake(
    *,
    workbook: Path | None,
    published: Path,
    truth: Path,
    classification: str,
    environment: str,
    forecasting: ForecastConfig,
) -> None:
    """Split the workbook into published data and evaluator-only truth."""
    require_classification(classification, environment)
    if (workbook is None) != (classification == "synthetic"):
        raise StepError("Synthetic data is generated; approved data needs a workbook")
    _require_empty(published)
    _require_empty(truth)
    # Cloud mounts cannot hold owner-only directories, so ingest locally and copy.
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        if workbook is None:
            workbook = root / "source" / "synthetic.xlsx"
            generate_synthetic_workbook(workbook)
        elif workbook.is_dir():
            files = sorted(workbook.glob("*.xlsx"))
            if len(files) != 1:
                raise StepError(f"Expected one workbook in the intake folder, found {len(files)}")
            workbook = files[0]
        ingest_workbook(
            workbook,
            root / "published",
            restricted_root=root / "restricted",
            rounding=forecasting.rounding_units(),
        )
        shutil.copyfile(
            root / "restricted" / "fy2027_holdout_truth.parquet",
            truth / "fy2027_holdout_truth.parquet",
        )
        shutil.copytree(root / "published" / "processed", published, dirs_exist_ok=True)
    # Written last: readers treat a folder without it as incomplete.
    _write_json(published / "dataset.json", {"classification": classification})


# -------------------------------------------------------------------------- prepare


def load_dataset(root: Path) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Read an intake version or a Fabric snapshot (observations/ plus hierarchy.parquet)."""
    marker = root / "dataset.json"
    if not marker.exists():
        raise FileNotFoundError("Dataset has no completion marker; the copy did not finish")
    classification = _read_json(marker)["classification"]
    if classification not in CLASSIFICATIONS:
        raise StepError("Unknown data classification")
    if (root / "observations").is_dir():
        files = sorted((root / "observations").rglob("*.parquet"))
    else:
        files = [root / f"{name}.mltable" / f"{name}.parquet" for name in PUBLISHED_PARTITIONS]
    if not files:
        raise FileNotFoundError("Dataset has no observation files")
    observations = pd.concat([pd.read_parquet(path) for path in files], ignore_index=True)
    hierarchy = pd.read_parquet(root / "hierarchy.parquet")
    raise_on_errors(validate_hierarchy(hierarchy))
    raise_on_errors(validate_observations(observations))
    raise_on_errors(validate_observation_hierarchy(observations, hierarchy))
    observations["month_start"] = pd.to_datetime(observations["month_start"])
    for column in ("actual_value", "budget_value", "budget_fy_total"):
        observations[column] = pd.to_numeric(observations[column]).astype(float)
    return observations, hierarchy, classification


def _calendar(frame: pd.DataFrame) -> pd.DataFrame:
    month = frame["month_start"].dt.month
    fiscal = (month - 6) % 12 + 1
    return frame.assign(calendar_month=month, fiscal_month=fiscal, months_to_fy_end=12 - fiscal)


def _training_frame(history: pd.DataFrame, minimum_months: int) -> pd.DataFrame:
    counts = history.groupby("node_id")["month_start"].transform("count")
    frame = history.loc[counts.ge(minimum_months), ["node_id", "month_start", "actual_value"]]
    return _calendar(frame).sort_values(["node_id", "month_start"]).reset_index(drop=True)


def _split(
    dataset: Path, cutoff: pd.Timestamp, environment: str, forecasting: ForecastConfig
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str]:
    """Actuals up to the cutoff, and the planned rows of the forecast horizon after it."""
    observations, hierarchy, classification = load_dataset(dataset)
    require_classification(classification, environment)
    horizon_end = cutoff + pd.DateOffset(months=forecasting.forecast_horizon)
    month = observations["month_start"]
    known = month.le(cutoff) & observations["actual_value"].notna()
    if not observations.loc[known, "month_start"].eq(cutoff).any():
        raise StepError("No actuals exist for the cutoff month; the source data is stale")
    future = observations[month.gt(cutoff) & month.le(horizon_end)]
    return observations[known], future, hierarchy, classification


def _write_training(series: pd.DataFrame, directory: Path, minimum_months: int) -> list[str]:
    frame = _training_frame(series, minimum_months)
    if frame.empty:
        raise StepError("A KPI has no series with enough history to train")
    _require_empty(directory)
    frame.to_parquet(directory / "data.parquet", index=False)
    (directory / "MLTable").write_text(
        "paths:\n  - file: ./data.parquet\ntransformations:\n  - read_parquet: {}\n",
        encoding="utf-8",
    )
    return sorted(frame["node_id"].unique())


def _write_inputs(path: Path, context: pd.DataFrame, wanted: pd.DataFrame) -> None:
    columns = ["node_id", "month_start", "actual_value"]
    # Future targets are blanked here, so test actuals never reach a model.
    frame = pd.concat([context[columns], wanted[columns].assign(actual_value=np.nan)])
    _calendar(frame).to_parquet(path, index=False)


def _write_prepared(
    output: Path,
    history: pd.DataFrame,
    future: pd.DataFrame,
    hierarchy: pd.DataFrame,
    context: dict,
) -> None:
    history.to_parquet(output / "history.parquet", index=False)
    future.to_parquet(output / "future.parquet", index=False)
    hierarchy.to_parquet(output / "hierarchy.parquet", index=False)
    # The AutoML image cannot install this package, so ship the one file it needs.
    shutil.copyfile(automl_predict.__file__, output / "automl_predict.py")
    _write_json(output / "context.json", context)


def prepare(
    *,
    dataset: Path,
    output: Path,
    training: dict[str, Path] | None,
    cutoff: str,
    environment: str,
    forecasting: ForecastConfig,
    bundle: Path | None = None,
) -> None:
    """Build AutoML inputs that contain no actual after ``cutoff``.

    With ``training`` folders, models are fitted up to the cutoff. With ``bundle``, only
    the months after the model was trained are passed on, as context for the forecast.
    """
    if (training is None) == (bundle is None):
        raise StepError("Provide either training outputs or a trained bundle")
    settings = forecasting.training
    cutoff_month = _month(cutoff)
    history, future, hierarchy, classification = _split(
        dataset, cutoff_month, environment, forecasting
    )
    leaves = future[future["level"].eq("L4")]
    # Reconciliation needs all six KPIs for each customer month.
    complete = leaves.groupby(["node_id", "month_start"])["kpi"].transform("nunique").eq(len(KPIS))
    if leaves.empty or not complete.all():
        raise StepError("Each planned customer month needs a row for all six KPIs")

    context_start, trained_series = cutoff_month, {}
    if bundle is not None:
        manifest = require_usable_bundle(bundle, environment)
        if manifest["config_fingerprint"] != forecasting.fingerprint():
            raise StepError("The model was approved for a different forecasting configuration")
        context_start = _month(manifest["cutoff"])
        age = (cutoff_month.year - context_start.year) * 12 + (
            cutoff_month.month - context_start.month
        )
        if age < 0:
            raise StepError("The model was trained on months after this cutoff")
        if age > settings.maximum_model_age_months:
            raise StepError(f"The model is {age} months old; refit it before forecasting")
        trained_series = manifest["trained_series"]

    _require_empty(output)
    inputs = output / "inputs"
    inputs.mkdir()
    for kpi in KPIS:
        level = forecasting.kpis[kpi].training_level
        series = history[history["kpi"].eq(kpi) & history["level"].eq(level)]
        if training is not None:
            trained_series[kpi] = _write_training(
                series, training[kpi], settings.minimum_training_months
            )
        planned = future[future["kpi"].eq(kpi) & future["level"].eq(level)]
        wanted = planned[planned["node_id"].isin(trained_series[kpi])]
        context = series[
            series["month_start"].gt(context_start) & series["node_id"].isin(wanted["node_id"])
        ]
        _write_inputs(inputs / f"{kpi}.parquet", context, wanted)

    _write_prepared(
        output,
        history,
        future,
        hierarchy,
        {
            "classification": classification,
            "cutoff": cutoff_month.date().isoformat(),
            "config_fingerprint": forecasting.fingerprint(),
            "trained_series": trained_series,
        },
    )
    print(f"Prepared {leaves['node_id'].nunique()} customers up to {cutoff_month.date()}")


# ------------------------------------------------------------------------- finalise


def seasonal_naive_forecast(history: pd.DataFrame, future: pd.DataFrame) -> pd.Series:
    """Repeat each series' latest value for the same calendar month, for many series at once."""
    cutoff = history["month_start"].max()
    recent = history[history["month_start"].gt(cutoff - pd.DateOffset(months=12))]
    recent = recent.assign(month=recent["month_start"].dt.month)
    keys = future[["node_id", "kpi"]].assign(month=future["month_start"].dt.month)
    merged = keys.merge(
        recent[["node_id", "kpi", "month", "actual_value"]],
        on=["node_id", "kpi", "month"],
        how="left",
        validate="many_to_one",
    )
    return pd.Series(merged["actual_value"].to_numpy(), index=future.index, dtype=float)


def _ancestors(nodes: pd.Series, parents: pd.Series, level: str) -> pd.Series:
    """The node at ``level`` above each customer."""
    for _ in range(LEVELS.index("L4") - LEVELS.index(level)):
        nodes = nodes.map(parents)
    return nodes


def customer_shares(
    history: pd.DataFrame, customers: pd.DataFrame, parents: pd.Series, level: str
) -> pd.DataFrame:
    """Share of each customer month in its ancestor's total, for one additive KPI.

    The weight is the customer's mean over the last 12 closed months; a customer without
    actuals uses its own budget. Only customers planned for a month receive a share, so
    a customer that leaves passes its part to the others.
    """
    cutoff = history["month_start"].max()
    recent = history[history["month_start"].gt(cutoff - pd.DateOffset(months=12))]
    weight = customers["node_id"].map(recent.groupby("node_id")["actual_value"].mean())
    budget = customers.groupby("node_id")["budget_value"].transform("mean")
    # A customer with negative margin or billings cannot hold a negative part of a total.
    weight = weight.fillna(budget).fillna(0.0).clip(lower=0.0)
    ancestor = _ancestors(customers["node_id"], parents, level)
    if ancestor.isna().any():
        raise StepError("A customer has no parent at the training level")
    group = [ancestor, customers["month_start"]]
    total = weight.groupby(group).transform("sum")
    count = weight.groupby(group).transform("size")
    share = (weight / total.where(total.gt(0))).fillna(1.0 / count)
    return customers[["node_id", "month_start"]].assign(ancestor=ancestor, share=share)


def allocate_to_customers(
    model: pd.DataFrame,
    history: pd.DataFrame,
    future: pd.DataFrame,
    hierarchy: pd.DataFrame,
    kpi: str,
    level: str,
) -> pd.DataFrame:
    """Turn forecasts made at a higher level into customer forecasts that add up to them."""
    parents = hierarchy.set_index("node_id")["parent_node_id"]
    leaves = future["kpi"].eq(kpi) & future["level"].eq("L4")
    past = history[history["kpi"].eq(kpi) & history["level"].eq("L4")]
    shares = customer_shares(past, future[leaves], parents, level)
    model = model[np.isfinite(model["forecast"]) & model["node_id"].isin(shares["ancestor"])]
    results = []
    for month, forecasts in model.groupby("month_start"):
        results.append(
            top_down_allocate(
                forecasts[["node_id", "forecast"]].rename(columns={"node_id": "parent_node_id"}),
                shares.loc[shares["month_start"].eq(month)]
                .drop(columns="month_start")
                .rename(columns={"ancestor": "parent_node_id"}),
            ).assign(month_start=month, kpi=kpi)
        )
    if not results:
        raise StepError(f"The {kpi} model gave no usable forecast")
    return pd.concat(results, ignore_index=True)[[*KEYS, "forecast"]]


def _read_predictions(predictions: Path) -> pd.DataFrame:
    files = sorted(predictions.glob("*.parquet"))
    if not files:
        raise StepError("The prediction step produced no files")
    model = pd.concat([pd.read_parquet(path) for path in files], ignore_index=True)
    model["month_start"] = pd.to_datetime(model["month_start"])
    return model


def _customer_forecasts(
    history: pd.DataFrame,
    future: pd.DataFrame,
    hierarchy: pd.DataFrame,
    model: pd.DataFrame,
    training_levels: dict[str, str],
) -> pd.DataFrame:
    """Use the model where it gave a usable value, then seasonal naive, then budget."""
    parts = [model[~model["kpi"].isin([k for k, v in training_levels.items() if v != "L4"])]]
    for kpi, level in training_levels.items():
        if level != "L4":
            rows = model[model["kpi"].eq(kpi)]
            parts.append(allocate_to_customers(rows, history, future, hierarchy, kpi, level))
    model = pd.concat(parts, ignore_index=True)
    future = future[future["level"].eq("L4") & future["kpi"].isin(training_levels)]
    future = future.reset_index(drop=True)
    frame = future[[*KEYS, "budget_value"]].merge(
        model[[*KEYS, "forecast"]], on=KEYS, how="left", validate="one_to_one"
    )
    frame["forecast"] = frame["forecast"].where(np.isfinite(frame["forecast"]))
    naive = seasonal_naive_forecast(history, frame)
    frame["source"] = np.select(
        [frame["forecast"].notna(), naive.notna(), frame["budget_value"].notna()],
        ["automl", "seasonal_naive", "budget"],
        default="none",
    )
    frame["forecast"] = frame["forecast"].fillna(naive).fillna(frame["budget_value"])
    uncovered = int(frame["source"].eq("none").sum())
    if uncovered:
        raise StepError(f"{uncovered} customer forecasts have no model, history or budget")
    lower = frame["kpi"].map({"Utilisation": MINIMUM_UTILISATION, "ChargeableHours": 0.0})
    upper = frame["kpi"].map({"Utilisation": 1.0})
    lower = lower.where(frame["kpi"].ne("DebtorDays"), 0.0)
    frame["forecast"] = frame["forecast"].clip(lower.fillna(-np.inf), upper.fillna(np.inf))
    return frame


def _reconcile(
    customers: pd.DataFrame, hierarchy: pd.DataFrame, origin: pd.Timestamp
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reconcile month by month, because customers join and leave during the horizon."""
    parents = hierarchy.set_index("node_id")["parent_node_id"]
    results = []
    components = []
    for month, frame in customers.groupby("month_start"):
        active = set(frame["node_id"])
        layer = active
        while layer:
            layer = {parents[node] for node in layer} - {""}
            layer = {node for node in layer if pd.notna(node)}
            active |= layer
        wide = frame.pivot(index="node_id", columns="kpi", values="forecast")
        available = (wide["ChargeableHours"] / wide["Utilisation"]).clip(
            lower=MINIMUM_AVAILABLE_HOURS
        )
        reconciled = reconcile_customer_forecasts(
            frame[[*KEYS, "forecast"]].assign(forecast_origin=origin),
            pd.DataFrame(
                {
                    "node_id": available.index,
                    "month_start": month,
                    "forecast_origin": origin,
                    "available_hours": available.to_numpy(),
                }
            ),
            hierarchy[hierarchy["node_id"].isin(active)],
            utilisation_policy="derive",
            negative_revenue_policy="zero_weight",
            undefined_debtor_days_policy="null",
        )
        results.append(reconciled)

        positive = frame.pivot(index="node_id", columns="kpi", values="forecast")
        positive["_weight"] = positive["Revenue"].clip(lower=0)
        positive["_debt"] = positive["DebtorDays"].fillna(0) * positive["_weight"]
        current = positive[["_weight", "_debt"]].reset_index()
        for depth in ("L4", "L3", "L2", "L1"):
            current = current.copy()
            if depth != "L4":
                current["node_id"] = current["node_id"].map(parents)
                current = current.groupby("node_id", as_index=False)[["_weight", "_debt"]].sum()
            eligible = hierarchy[hierarchy["level"].eq(depth)]["node_id"]
            current = current[current["node_id"].isin(eligible)]
            if current.empty:
                continue
            components.extend(
                [
                    current.assign(
                        month_start=month, kpi="PositiveRevenueWeight", value=current["_weight"]
                    ).drop(columns=["_weight", "_debt"]),
                    current.assign(
                        month_start=month, kpi="DebtorNumerator", value=current["_debt"]
                    ).drop(columns=["_weight", "_debt"]),
                ]
            )
    reconciled = pd.concat(results, ignore_index=True)
    component_frame = (
        pd.concat(components, ignore_index=True)
        if components
        else pd.DataFrame(columns=["node_id", "kpi", "month_start", "value"])
    )
    return reconciled, component_frame


def financial_year_projection(
    history: pd.DataFrame,
    monthly: pd.DataFrame,
    future: pd.DataFrame,
    debt_components: pd.DataFrame | None = None,
    hierarchy: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Project each financial year the forecast completes, for every node and KPI."""
    columns = [*KEYS, "value", "part"]
    actual = history.rename(columns={"actual_value": "value"}).assign(part="ytd")[columns]
    ahead = monthly.rename(columns={"forecast_value": "value"}).assign(part="remaining")[columns]
    data = pd.concat([actual, ahead], ignore_index=True)
    actual_wide = history.pivot(
        index=["node_id", "month_start"], columns="kpi", values="actual_value"
    ).reindex(columns=list(KPIS))
    actual_component_rows = []
    for month, group in actual_wide.groupby("month_start"):
        current = group[["Revenue", "DebtorDays"]].copy()
        current["_weight"] = current["Revenue"].clip(lower=0).where(current["DebtorDays"].notna())
        current["_debt"] = current["DebtorDays"].fillna(0) * current["_weight"]
        current = current.reset_index()[["node_id", "_weight", "_debt"]]
        if hierarchy is not None:
            parents = hierarchy.set_index("node_id")["parent_node_id"]
            aggregated = current.copy()
            for depth in ("L4", "L3", "L2", "L1"):
                if depth == "L4":
                    eligible = hierarchy[hierarchy["level"].eq(depth)]["node_id"]
                    part = aggregated[aggregated["node_id"].isin(eligible)].copy()
                else:
                    aggregated = aggregated.copy()
                    aggregated["node_id"] = aggregated["node_id"].map(parents)
                    aggregated = aggregated.groupby("node_id", as_index=False)[
                        ["_weight", "_debt"]
                    ].sum()
                    eligible = hierarchy[hierarchy["level"].eq(depth)]["node_id"]
                    part = aggregated[aggregated["node_id"].isin(eligible)].copy()
                for kpi, column in (
                    ("PositiveRevenueWeight", "_weight"),
                    ("DebtorNumerator", "_debt"),
                ):
                    actual_component_rows.append(
                        part.assign(month_start=month, kpi=kpi, value=part[column])[
                            ["node_id", "kpi", "month_start", "value"]
                        ]
                    )
        else:
            part = current.copy()
            for kpi, column in (
                ("PositiveRevenueWeight", "_weight"),
                ("DebtorNumerator", "_debt"),
            ):
                actual_component_rows.append(
                    part.assign(month_start=month, kpi=kpi, value=part[column])[
                        ["node_id", "kpi", "month_start", "value"]
                    ]
                )
    actual_components = (
        pd.concat(actual_component_rows, ignore_index=True)
        if actual_component_rows
        else pd.DataFrame(columns=["node_id", "kpi", "month_start", "value"])
    ).assign(part="ytd")[columns]
    data = pd.concat([data, actual_components], ignore_index=True)
    if debt_components is not None and not debt_components.empty:
        components = debt_components.rename(columns={"value": "value"}).assign(part="remaining")[
            columns
        ]
        data = pd.concat([data, components], ignore_index=True)

    def year(dates: pd.Series) -> pd.Series:
        return dates.dt.year + dates.dt.month.ge(6)

    data["fiscal_year"] = year(data["month_start"])
    last = ahead["month_start"].max()
    first = year(ahead["month_start"]).min()
    # A year that the horizon only partly covers has no year-end position yet.
    data = data[data["fiscal_year"].between(first, last.year if last.month >= 5 else last.year - 1)]
    index = ["node_id", "fiscal_year", "part"]
    wide = data.pivot(index=[*index, "month_start"], columns="kpi", values="value")
    wide = wide.reindex(columns=[*KPIS, "PositiveRevenueWeight", "DebtorNumerator"])
    additive = wide[sorted(ADDITIVE_KPIS)].groupby(level=index).sum().unstack("part", fill_value=0)
    additive = additive.stack("kpi", future_stack=True).reindex(
        columns=["ytd", "remaining"], fill_value=0
    )
    additive["projected"] = additive.sum(axis=1)

    weights = pd.DataFrame(index=wide.index)
    usable = wide["Utilisation"].gt(0)
    weights["hours"] = wide["ChargeableHours"].where(usable)
    weights["available"] = weights["hours"] / wide["Utilisation"].where(usable)
    unknown_utilisation = wide["ChargeableHours"].eq(0) & wide["Utilisation"].eq(0)
    weights["unknown_utilisation"] = unknown_utilisation.astype(int)
    fallback_revenue = wide["Revenue"].clip(lower=0).where(wide["DebtorDays"].notna())
    component_revenue = (
        wide["PositiveRevenueWeight"]
        if "PositiveRevenueWeight" in wide.columns
        else pd.Series(index=wide.index, dtype=float)
    )
    component_debt = (
        wide["DebtorNumerator"]
        if "DebtorNumerator" in wide.columns
        else pd.Series(index=wide.index, dtype=float)
    )
    weights["revenue"] = component_revenue.combine_first(fallback_revenue)
    weights["debt"] = component_debt.combine_first(wide["DebtorDays"] * weights["revenue"])
    parts = weights.groupby(level=index).sum()
    total = weights.groupby(level=["node_id", "fiscal_year"]).sum()

    def ratios(sums: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "Utilisation": sums["hours"].div(
                    sums["available"].where(
                        sums["available"].gt(0) & sums["unknown_utilisation"].eq(0)
                    )
                ),
                "DebtorDays": sums["debt"] / sums["revenue"].where(sums["revenue"].gt(0)),
            }
        ).rename_axis(columns="kpi")

    weighted = ratios(parts).stack(future_stack=True).unstack("part")
    weighted = weighted.reindex(columns=["ytd", "remaining"])
    weighted["projected"] = ratios(total).stack(future_stack=True)

    result = pd.concat([additive, weighted]).reset_index()
    budgets = pd.concat([history, future], ignore_index=True)
    budgets = budgets.assign(fiscal_year=year(budgets["month_start"])).sort_values("month_start")
    budgets = budgets.groupby(["node_id", "kpi", "fiscal_year"])["budget_fy_total"].last()
    result = result.merge(
        budgets.rename("annual_budget").reset_index(),
        on=["node_id", "kpi", "fiscal_year"],
        how="left",
    )
    keys = ["node_id", "kpi", "fiscal_year"]
    first_forecast = (
        ahead.assign(fiscal_year=year(ahead["month_start"]))
        .groupby(keys)["month_start"]
        .min()
        .rename("first_forecast")
        .reset_index()
    )
    closed = history[np.isfinite(history["actual_value"])].copy()
    closed["fiscal_year"] = year(closed["month_start"])
    closed = closed.merge(first_forecast, on=keys, how="inner")
    closed = closed[closed["month_start"] < closed["first_forecast"]]
    counts = closed.groupby(keys)["month_start"].nunique().rename("actual_months").reset_index()
    coverage = first_forecast.merge(counts, on=keys, how="left")
    expected = (coverage["first_forecast"].dt.year - (coverage["fiscal_year"] - 1)) * 12
    expected += coverage["first_forecast"].dt.month - 6
    coverage["incomplete"] = coverage["actual_months"].fillna(0) < expected
    result = result.merge(coverage[keys + ["incomplete"]], on=keys, how="left")
    dependencies = coverage[coverage["kpi"].isin(["Revenue", "ChargeableHours"])].copy()
    dependencies["kpi"] = dependencies["kpi"].map(
        {"Revenue": "DebtorDays", "ChargeableHours": "Utilisation"}
    )
    dependencies = dependencies[keys + ["incomplete"]].rename(
        columns={"incomplete": "dependency_incomplete"}
    )
    result = result.merge(dependencies, on=keys, how="left")
    weighted = result["kpi"].isin(["DebtorDays", "Utilisation"])
    incomplete = result["incomplete"].fillna(True) | (
        weighted & result["dependency_incomplete"].fillna(True)
    )
    result.loc[incomplete, ["ytd", "projected"]] = np.nan
    result = result.drop(columns=["incomplete", "dependency_incomplete"])
    result["projected_variance"] = result["projected"] - result["annual_budget"]
    return result.rename(
        columns={
            "ytd": "ytd_actual",
            "remaining": "remaining_forecast",
            "projected": "projected_fy_actual",
        }
    )


def evaluate_forecasts(
    monthly: pd.DataFrame,
    history: pd.DataFrame,
    levels: pd.Series,
    *,
    model: str,
    window: str,
    tolerance: float,
    bias_limits: tuple[float, float] | None,
    kpis: tuple[str, ...] = KPIS,
) -> pd.DataFrame:
    """Compare with both baselines on identical node months, for each KPI and level."""
    frame = monthly.assign(
        naive=seasonal_naive_forecast(history, monthly), level=monthly["node_id"].map(levels)
    )
    columns = ["actual_value", "forecast_value", "budget_value", "naive"]
    measurable = (
        np.isfinite(frame[columns[:3]]).all(axis=1)
        & frame["kpi"].isin(kpis)
        & frame["level"].isin(LEVELS)
    )
    if (measurable & ~np.isfinite(frame["naive"])).any():
        raise StepError("Seasonal-naive baseline is missing for evaluated observations")
    frame = frame[np.isfinite(frame[columns]).all(axis=1)]
    rows = []
    for kpi in kpis:
        for level in LEVELS:
            data = frame[frame["kpi"].eq(kpi) & frame["level"].eq(level)].reset_index(drop=True)
            if data.empty:
                raise StepError(f"No comparable {kpi} observations at {level}")
            actual = data["actual_value"]
            scores = {name: wape(actual, data[name]) for name in columns[1:]}
            row = {
                "kpi": kpi,
                "hierarchy_level": level,
                "evaluation_window": window,
                "observations": len(data),
            }
            for name, column in (
                (model, "forecast_value"),
                ("budget", "budget_value"),
                ("seasonal_naive", "naive"),
            ):
                record = {
                    **row,
                    "model": name,
                    "wape": scores[column],
                    "rmse": rmse(actual, data[column]),
                    "bias": bias(actual, data[column]),
                    "baseline_comparison": "baseline",
                    "reconciliation_status": "not_applicable",
                }
                if column == "forecast_value":
                    better = baseline_acceptance(
                        scores[column], scores["budget_value"], scores["naive"], tolerance
                    )
                    unbiased = bias_limits is None or (
                        bias_limits[0] <= record["bias"] <= bias_limits[1]
                    )
                    record["baseline_comparison"] = "passed" if better else "failed"
                    record["bias_status"] = "passed" if unbiased else "failed"
                    record["reconciliation_status"] = "passed"
                rows.append(record)
    return pd.DataFrame(rows)[[*MODEL_EVALUATION_COLUMNS, "bias_status", "observations"]]


def _gate_settings(
    environment: EnvironmentConfig,
) -> tuple[bool, float, tuple[float, float] | None]:
    """Dev reports business gates; Stage and Prod enforce approved business limits."""
    governance = environment.governance
    enforced = environment.environment != "dev"
    if enforced and (governance.acceptance_tolerance is None or governance.bias_limits is None):
        raise StepError(
            "Set governance.acceptance_tolerance and governance.bias_limits before training here"
        )
    return enforced, governance.acceptance_tolerance or 0.0, governance.bias_limits


def _check_additivity(monthly: pd.DataFrame, levels: pd.Series) -> bool:
    data = monthly[monthly["kpi"].isin(ADDITIVE_KPIS)]
    totals = data.groupby([data["node_id"].map(levels), "kpi", "month_start"])[
        "forecast_value"
    ].sum()
    totals = totals.unstack(0)
    return all(
        np.allclose(totals[level], totals["L4"], rtol=1e-9, atol=1e-3)
        for level in ("L1", "L2", "L3")
    )


def finalise(
    *,
    prepared: Path,
    predictions: Path,
    output: Path,
    environment: EnvironmentConfig,
    forecasting: ForecastConfig,
    origin: str,
    model_version: str,
    models: dict[str, Path] | None = None,
    bundle_output: Path | None = None,
    approved: Path | None = None,
    archive: Path | None = None,
) -> None:
    """Reconcile and write the forecasts; when training, apply the gates and bundle models."""
    context = _read_json(prepared / "context.json")
    require_classification(context["classification"], environment.environment)
    training = models is not None
    if training != (bundle_output is not None):
        raise StepError("Models and a bundle output are required together")
    forecast_origin = pd.Timestamp(origin)
    if forecast_origin.tzinfo is None:
        raise StepError("Forecast origin must include a timezone")
    enforced, tolerance, bias_limits = _gate_settings(environment) if training else (True, 0, None)

    _require_empty(output)
    history = pd.read_parquet(prepared / "history.parquet")
    future = pd.read_parquet(prepared / "future.parquet")
    hierarchy = pd.read_parquet(prepared / "hierarchy.parquet")
    levels = hierarchy.set_index("node_id")["level"]
    customers = _customer_forecasts(
        history,
        future,
        hierarchy,
        _read_predictions(predictions),
        {kpi: forecasting.kpis[kpi].training_level for kpi in KPIS},
    )
    monthly, debt_components = _reconcile(customers, hierarchy, forecast_origin)
    monthly = monthly.rename(columns={"forecast": "forecast_value"})
    monthly = monthly.merge(
        future[[*KEYS, "actual_value", "budget_value"]], on=KEYS, how="left", validate="one_to_one"
    )
    monthly["variance"] = monthly["forecast_value"] - monthly["budget_value"]
    monthly["model_version"] = model_version
    sources = customers[[*KEYS, "source"]].rename(columns={"source": "forecast_source"})
    monthly = monthly.merge(sources, on=KEYS, how="left", validate="one_to_one")
    monthly["forecast_source"] = monthly["forecast_source"].fillna("aggregated")

    coverage = customers["source"].eq("automl").groupby(customers["kpi"]).mean()
    minimum = forecasting.training.minimum_customer_coverage
    failures = [f"coverage:{kpi}" for kpi in coverage.index[coverage.lt(minimum)]]
    if not _check_additivity(monthly, levels):
        failures.append("reconciliation")
    operational_failures = bool(failures)

    evaluated = monthly["actual_value"].notna().any()
    if training and evaluated:
        months = monthly["month_start"]
        report = evaluate_forecasts(
            monthly,
            history,
            levels,
            model=model_version,
            window=f"{months.min():%Y-%m}..{months.max():%Y-%m}",
            tolerance=tolerance,
            bias_limits=bias_limits,
        )
        report.to_parquet(output / "model_evaluation.parquet", index=False)
        candidate = report[report["model"].eq(model_version)]
        for gate in ("baseline_comparison", "bias_status"):
            failed = candidate[candidate[gate].eq("failed")]
            failures += [
                f"{gate}:{k}/{v}" for k, v in failed[["kpi", "hierarchy_level"]].to_numpy()
            ]
        summary = candidate.pivot(index="kpi", columns="hierarchy_level", values="wape")
        print("WAPE by KPI and level\n" + summary.round(4).to_string())
    elif training:
        # A refit has no unseen actuals, so it inherits approval from its candidate.
        if approved is None:
            raise StepError("A refit needs the approved candidate it is based on")
        candidate_manifest = require_usable_bundle(approved, environment.environment)
        if candidate_manifest["config_fingerprint"] != forecasting.fingerprint():
            raise StepError("The refit does not use the approved forecasting configuration")
        if candidate_manifest["classification"] != context["classification"]:
            raise StepError("The refit and its candidate use different classes of data")

    # Spark in Fabric cannot read timestamps in nanoseconds.
    monthly[[*MONTHLY_FORECAST_COLUMNS, "forecast_source"]].to_parquet(
        output / "monthly_kpi_forecast.parquet", index=False, coerce_timestamps="us"
    )
    projection = financial_year_projection(
        history, monthly, future, debt_components, hierarchy
    ).assign(forecast_origin=forecast_origin, model_version=model_version)
    projection[FY_PROJECTION_COLUMNS].to_parquet(
        output / "financial_year_projection.parquet", index=False, coerce_timestamps="us"
    )
    run = {
        "classification": context["classification"],
        "cutoff": context["cutoff"],
        "forecast_origin": forecast_origin.isoformat(),
        "model_version": model_version,
        "coverage": {kpi: round(float(value), 4) for kpi, value in coverage.items()},
        "fallback_forecasts": int(customers["source"].ne("automl").sum()),
        "monthly_rows": len(monthly),
        "projection_rows": len(projection),
        "gate_failures": failures,
        "files": {path.name: _file_hash(path) for path in sorted(output.glob("*.parquet"))},
    }
    if failures:
        print("Failed gates: " + ", ".join(failures))
    if failures and (enforced or operational_failures):
        _write_json(output / "rejected.json", run)
        raise GateFailure(f"{len(failures)} quality gates failed")
    if models is not None and bundle_output is not None:
        _write_bundle(
            bundle_output,
            models,
            {
                **{key: context[key] for key in ("classification", "cutoff", "trained_series")},
                "config_fingerprint": context["config_fingerprint"],
                "kind": "candidate" if evaluated else "refit",
                "gates_passed": not failures,
                "environment": environment.environment,
            },
        )
    if archive is not None:
        _require_empty(archive)
        shutil.copytree(output, archive, dirs_exist_ok=True)
        _write_json(archive / "run.json", run)
    # Written last: Fabric must only load folders that contain run.json.
    _write_json(output / "run.json", run)
    print(f"Wrote {len(monthly)} monthly forecasts and {len(projection)} projections")


# ----------------------------------------------------------------------- comparison


def prepare_comparison(
    *,
    dataset: Path,
    output: Path,
    training: dict[str, Path],
    cutoff: str,
    environment: str,
    forecasting: ForecastConfig,
) -> None:
    """Build one AutoML input for each additive KPI at each of the four levels."""
    if set(training) != set(COMPARISON_MODELS):
        raise StepError("The comparison needs a model for each additive KPI and level")
    cutoff_month = _month(cutoff)
    history, future, hierarchy, classification = _split(
        dataset, cutoff_month, environment, forecasting
    )
    _require_empty(output)
    (output / "inputs").mkdir()
    for name in COMPARISON_MODELS:
        kpi, level = name.split("-")
        series = history[history["kpi"].eq(kpi) & history["level"].eq(level)]
        trained = _write_training(
            series, training[name], forecasting.training.minimum_training_months
        )
        planned = future[future["kpi"].eq(kpi) & future["level"].eq(level)]
        wanted = planned[planned["node_id"].isin(trained)]
        _write_inputs(output / "inputs" / f"{name}.parquet", series.iloc[:0], wanted)
    _write_prepared(
        output,
        history,
        future,
        hierarchy,
        {"classification": classification, "cutoff": cutoff_month.date().isoformat()},
    )


def recommend_strategies(report: pd.DataFrame) -> dict[str, dict]:
    """Rank by WAPE relative to the stronger baseline, averaged over the four levels.

    Plain WAPE would let the noisy customer level decide alone. Bottom-up stays unless
    another strategy is clearly better, because it needs no allocation.
    """
    keys = ["kpi", "hierarchy_level"]
    baselines = report[report["model"].isin(["budget", "seasonal_naive"])]
    stronger = baselines.groupby(keys)["wape"].min().rename("stronger")
    scored = report[report["model"].isin(STRATEGIES.values())].join(stronger, on=keys)
    scored["relative"] = scored["wape"] / scored["stronger"].clip(lower=1e-6)
    scores = scored.groupby(["kpi", "model"])["relative"].mean().unstack()
    result = {}
    for kpi, row in scores.iterrows():
        best = row.idxmin()
        if row["bottom_up"] <= row[best] * (1 + COMPARISON_MARGIN):
            best = "bottom_up"
        level = next(level for level, name in STRATEGIES.items() if name == best)
        result[kpi] = {
            "strategy": best,
            "training_level": level,
            "relative_wape": {name: round(float(value), 4) for name, value in row.items()},
        }
    return result


def compare_strategies(
    *, prepared: Path, predictions: Path, output: Path, environment: str
) -> None:
    """Score bottom-up, middle-out and top-down on the same months and customers."""
    context = _read_json(prepared / "context.json")
    require_classification(context["classification"], environment)
    history = pd.read_parquet(prepared / "history.parquet")
    future = pd.read_parquet(prepared / "future.parquet")
    hierarchy = pd.read_parquet(prepared / "hierarchy.parquet")
    levels = hierarchy.set_index("node_id")["level"]
    parents = hierarchy.set_index("node_id")["parent_node_id"]
    model = _read_predictions(predictions)
    model[["kpi", "level"]] = model["kpi"].str.split("-", expand=True)
    kpis = tuple(sorted(ADDITIVE_KPIS))
    months = future["month_start"]
    reports = []
    for level, strategy in STRATEGIES.items():
        customers = _customer_forecasts(
            history,
            future,
            hierarchy,
            model[model["level"].eq(level)].drop(columns="level"),
            dict.fromkeys(kpis, level),
        )
        rolled = [
            customers.assign(node_id=_ancestors(customers["node_id"], parents, target))
            .groupby(KEYS, as_index=False)["forecast"]
            .sum()
            for target in LEVELS
        ]
        monthly = pd.concat(rolled, ignore_index=True).rename(
            columns={"forecast": "forecast_value"}
        )
        monthly = monthly.merge(
            future[[*KEYS, "actual_value", "budget_value"]], on=KEYS, validate="one_to_one"
        )
        if not monthly["actual_value"].notna().any():
            raise StepError("The comparison needs actuals after the cutoff")
        reports.append(
            evaluate_forecasts(
                monthly,
                history,
                levels,
                model=strategy,
                window=f"{months.min():%Y-%m}..{months.max():%Y-%m}",
                tolerance=0.0,
                bias_limits=None,
                kpis=kpis,
            )
        )
    report = pd.concat(reports, ignore_index=True)
    # Every strategy is compared with the same baselines, so keep those rows once.
    report = report.drop_duplicates(["kpi", "hierarchy_level", "model"], ignore_index=True)
    recommendation = recommend_strategies(report)
    _require_empty(output)
    report.to_parquet(output / "strategy_comparison.parquet", index=False)
    _write_json(output / "recommendation.json", {"cutoff": context["cutoff"], **recommendation})
    table = report.pivot(index=["kpi", "hierarchy_level"], columns="model", values="wape")
    print("WAPE by strategy\n" + table.round(4).to_string())
    for kpi, choice in recommendation.items():
        print(f"{kpi}: {choice['strategy']} (training_level: {choice['training_level']})")


# -------------------------------------------------------------------------- bundles


def _file_hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def bundle_digest(bundle: Path) -> str:
    """One value covering every file name and its content."""
    digest = hashlib.sha256()
    for path in sorted(bundle.rglob("*")):
        if path.is_symlink():
            raise StepError("Bundles cannot contain links")
        if path.is_file():
            digest.update(f"{path.relative_to(bundle).as_posix()}\0{_file_hash(path)}\n".encode())
    return digest.hexdigest()


def _write_bundle(output: Path, models: dict[str, Path], manifest: dict) -> None:
    if set(models) != ALL_KPIS:
        raise StepError("A bundle needs one model for each of the six KPIs")
    _require_empty(output)
    for kpi, source in models.items():
        shutil.copytree(automl_predict.find_model(source), output / "models" / kpi)
    _write_json(output / MANIFEST, {"format": 1, **manifest})
    print(f"Bundle digest: {bundle_digest(output)}")


def require_usable_bundle(bundle: Path, environment: str) -> dict:
    manifest = _read_json(bundle / MANIFEST)
    if manifest.get("format") != 1:
        raise StepError("Unsupported bundle format")
    require_classification(manifest["classification"], environment)
    if environment != "dev" and not manifest["gates_passed"]:
        raise StepError("The model did not pass its quality gates")
    return manifest


def copy_release(*, source: Path, output: Path, environment: str, expected_digest: str) -> None:
    """Move a bundle between environments only if it is exactly what was approved."""
    require_usable_bundle(source, environment)
    actual = bundle_digest(source)
    if actual != expected_digest:
        raise StepError(f"Bundle digest {actual} is not the approved digest")
    _require_empty(output)
    shutil.copytree(source, output, dirs_exist_ok=True)
    if bundle_digest(output) != expected_digest:
        raise OSError("The copied bundle is damaged")
    print(f"Released bundle {actual}")


# -------------------------------------------------------------------------- holdout


def evaluate_holdout(
    *,
    forecasts: Path,
    truth: Path,
    dataset: Path,
    output: Path,
    environment: EnvironmentConfig,
) -> None:
    """Score frozen forecasts against the FY2027 truth; evaluator identity only."""
    run = _read_json(forecasts / "run.json")
    path = forecasts / "monthly_kpi_forecast.parquet"
    if _file_hash(path) != run["files"][path.name]:
        raise StepError("The forecasts changed after they were produced")
    _, tolerance, bias_limits = _gate_settings(environment)
    observations, hierarchy, _ = load_dataset(dataset)
    cutoff = _month(run["cutoff"])
    actual = pd.read_parquet(truth / "fy2027_holdout_truth.parquet")
    actual["month_start"] = pd.to_datetime(actual["month_start"])
    if actual["month_start"].min() <= cutoff:
        raise StepError("The model saw part of the holdout period")
    monthly = pd.read_parquet(path).drop(columns=["actual_value"])
    monthly = monthly.merge(actual[[*KEYS, "actual_value"]], on=KEYS, validate="one_to_one")
    history = observations[
        observations["month_start"].le(cutoff) & observations["actual_value"].notna()
    ]
    _require_empty(output)
    report = evaluate_forecasts(
        monthly,
        history,
        hierarchy.set_index("node_id")["level"],
        model=run["model_version"],
        window="FY2027 holdout",
        tolerance=tolerance,
        bias_limits=bias_limits,
    )
    report.to_parquet(output / "holdout_evaluation.parquet", index=False)
    candidate = report[report["model"].eq(run["model_version"])]
    passed = int(candidate["baseline_comparison"].eq("passed").sum())
    covered = len(monthly) / len(actual)
    _write_json(
        output / "holdout_summary.json",
        {"passed": passed, "total": len(candidate), "coverage": round(covered, 4), "run": run},
    )
    print(f"Holdout: {passed} of {len(candidate)} combinations beat both baselines")
