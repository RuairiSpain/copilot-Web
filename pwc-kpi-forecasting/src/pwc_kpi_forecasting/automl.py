"""Prepare isolated KPI training data and Azure ML forecasting job specifications."""

import json
import logging
import re
from pathlib import Path
from typing import Literal

import pandas as pd
import yaml

from pwc_kpi_forecasting.config import ForecastConfig
from pwc_kpi_forecasting.schema import ALL_KPIS

LOGGER = logging.getLogger(__name__)
TRAIN_COLUMNS = (
    "month_start",
    "node_id",
    "calendar_month",
    "fiscal_month",
    "months_to_fy_end",
    "actual_value",
)

ASSET_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def prepare_kpi_data(
    observations: pd.DataFrame,
    *,
    kpi: str,
    partition: Literal["train", "validation"],
    level: Literal["L3", "L4"] = "L4",
) -> pd.DataFrame:
    """Keep only one KPI and safe calendar features, never unrelated future actuals.

    Budgets are deliberately excluded until their publication time/version is
    available and checked for each evaluation origin.
    """
    if kpi not in ALL_KPIS:
        raise ValueError(f"Unknown KPI: {kpi}")
    required = set(TRAIN_COLUMNS) | {"kpi", "level"}
    missing = required - set(observations.columns)
    if missing:
        raise ValueError(f"Training data missing columns: {', '.join(sorted(missing))}")
    if partition not in {"train", "validation"} or level not in {"L3", "L4"}:
        raise ValueError("Only train/validation and L3/L4 selections are supported")
    selected = observations.loc[
        observations["kpi"].eq(kpi) & observations["level"].eq(level),
        list(TRAIN_COLUMNS),
    ].copy()
    if selected.empty:
        raise ValueError(f"No {level} {kpi} observations in {partition}")
    selected["month_start"] = pd.to_datetime(selected["month_start"], errors="coerce")
    dates = selected["month_start"]
    start, end = (
        ("2021-06-01", "2024-05-01") if partition == "train" else ("2024-06-01", "2025-05-01")
    )
    if dates.isna().any() or dates.dt.day.ne(1).any() or not dates.between(start, end).all():
        raise ValueError(f"{partition} contains dates outside its permitted monthly window")
    if selected["node_id"].isna().any() or selected["node_id"].astype(str).str.strip().eq("").any():
        raise ValueError("Training node IDs must be present")
    if selected.duplicated(["node_id", "month_start"]).any():
        raise ValueError("Duplicate node/month in KPI data")
    numeric = ["calendar_month", "fiscal_month", "months_to_fy_end", "actual_value"]
    for column in numeric:
        selected[column] = pd.to_numeric(selected[column], errors="coerce")
        if selected[column].isna().any():
            raise ValueError(f"{partition} contains missing or nonnumeric {column}")
        if not selected[column].map(lambda value: float("-inf") < value < float("inf")).all():
            raise ValueError(f"{partition} contains nonfinite {column}")
    fiscal_month = (dates.dt.month - 6) % 12 + 1
    if (
        selected["calendar_month"].ne(dates.dt.month)
        | selected["fiscal_month"].ne(fiscal_month)
        | selected["months_to_fy_end"].ne(12 - fiscal_month)
    ).any():
        raise ValueError(f"{partition} has inconsistent fiscal calendar features")
    if kpi == "Utilisation" and not selected["actual_value"].between(0, 1).all():
        raise ValueError("Utilisation training targets must be between zero and one")
    return selected.sort_values(["node_id", "month_start"]).reset_index(drop=True)


def write_kpi_mltables(
    train: pd.DataFrame,
    validation: pd.DataFrame,
    output: Path,
    *,
    kpi: str,
    level: Literal["L3", "L4"] = "L4",
    unseen_validation_nodes: Literal["error", "exclude"] = "error",
) -> dict[str, Path]:
    """Write two new local MLTable directories; no test/score/holdout is accepted.

    AutoML cannot score a series it never saw in training. With ``exclude`` such nodes
    are left out and listed in ``excluded_validation_nodes.json`` so that their fallback
    forecast can be evaluated and reported separately.
    """
    if unseen_validation_nodes not in {"error", "exclude"}:
        raise ValueError("Unknown policy for unseen validation nodes")
    frames = {
        "train": prepare_kpi_data(train, kpi=kpi, partition="train", level=level),
        "validation": prepare_kpi_data(validation, kpi=kpi, partition="validation", level=level),
    }
    known = frames["validation"]["node_id"].isin(frames["train"]["node_id"])
    excluded = sorted(frames["validation"].loc[~known, "node_id"].astype(str).unique())
    if excluded:
        if unseen_validation_nodes == "error":
            raise ValueError(
                "Validation contains nodes absent from training; evaluate fallback separately"
            )
        if not known.any():
            raise ValueError("No validation node has training history")
        frames["validation"] = frames["validation"][known].reset_index(drop=True)
        LOGGER.warning(
            "Validation nodes excluded",
            extra={
                "event_code": "validation_nodes_excluded",
                "issue_code": "unseen_validation_nodes",
                "issue_count": len(excluded),
            },
        )
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    if excluded:
        (output / "excluded_validation_nodes.json").write_text(
            json.dumps(excluded, indent=2), encoding="utf-8"
        )
    paths = {}
    for name, frame in frames.items():
        directory = output / name
        directory.mkdir()
        frame.to_parquet(directory / "data.parquet", index=False)
        (directory / "MLTable").write_text(
            "paths:\n  - file: ./data.parquet\ntransformations:\n  - read_parquet: {}\n",
            encoding="utf-8",
        )
        paths[name] = directory
    return paths


def _asset_reference(name: str, version: str) -> str:
    if not ASSET_PATTERN.fullmatch(name) or not ASSET_PATTERN.fullmatch(version):
        raise ValueError("Asset names and versions must be explicit, safe identifiers")
    if version.lower() == "latest":
        raise ValueError("Use an explicit immutable data asset version, not latest")
    return f"azureml:{name}:{version}"


def build_forecasting_job(
    *,
    kpi: str,
    level: Literal["L3", "L4"],
    train_name: str,
    train_version: str,
    validation_name: str,
    validation_version: str,
    compute_name: str,
    experiment_name: str,
    forecasting: ForecastConfig,
    timeout_minutes: int,
    trial_timeout_minutes: int,
    max_trials: int,
    max_concurrent_trials: int,
) -> dict:
    """Create a standard AutoML forecasting job, not an HTS component job.

    Caller must register the KPI- and level-specific MLTable directories and
    independently verify that both assets reference the intended partitions.
    """
    if kpi not in ALL_KPIS or level not in {"L3", "L4"}:
        raise ValueError("A supported KPI and hierarchy level are required")
    train_ref = _asset_reference(train_name, train_version)
    validation_ref = _asset_reference(validation_name, validation_version)
    if train_ref == validation_ref:
        raise ValueError("Training and validation assets must be distinct")
    if not ASSET_PATTERN.fullmatch(compute_name) or not ASSET_PATTERN.fullmatch(experiment_name):
        raise ValueError("Compute and experiment names must be safe identifiers")
    if min(timeout_minutes, trial_timeout_minutes, max_trials, max_concurrent_trials) < 1:
        raise ValueError("AutoML job limits must be positive")
    if trial_timeout_minutes > timeout_minutes or max_concurrent_trials > max_trials:
        raise ValueError("Trial limits cannot exceed their job limits")
    if (
        forecasting.time_column != "month_start"
        or forecasting.target_column != "actual_value"
        or forecasting.series_id_column != "node_id"
        or forecasting.primary_metric != "normalized_root_mean_squared_error"
    ):
        raise ValueError("Forecasting configuration does not match the prepared training contract")
    return {
        "$schema": "https://azuremlschemas.azureedge.net/latest/autoMLForecastingJob.schema.json",
        "type": "automl",
        "task": "forecasting",
        "display_name": f"{kpi}-{level}-forecasting",
        "experiment_name": experiment_name,
        "compute": f"azureml:{compute_name}",
        "training_data": {"type": "mltable", "path": train_ref},
        "validation_data": {"type": "mltable", "path": validation_ref},
        "target_column_name": "actual_value",
        "primary_metric": forecasting.primary_metric,
        "forecasting": {
            "time_column_name": "month_start",
            "time_series_id_column_names": ["node_id"],
            "forecast_horizon": forecasting.forecast_horizon,
            "frequency": forecasting.frequency,
        },
        "limits": {
            "timeout_minutes": timeout_minutes,
            "trial_timeout_minutes": trial_timeout_minutes,
            "max_trials": max_trials,
            "max_concurrent_trials": max_concurrent_trials,
            "enable_early_termination": True,
        },
        "tags": {"kpi": kpi, "hierarchy_level": level, "approach": "standard_automl"},
    }


def write_job_specification(job: dict, output: Path) -> None:
    """Write a non-overwriting job file for an explicitly reviewed Azure ML submission."""
    with Path(output).open("x", encoding="utf-8") as handle:
        yaml.safe_dump(job, handle, sort_keys=False)
