import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

from pwc_kpi_forecasting.automl import (
    build_forecasting_job,
    prepare_kpi_data,
    write_job_specification,
    write_kpi_mltables,
)
from pwc_kpi_forecasting.config import load_config

PROJECT = Path(__file__).parents[1]


def _observations(month: str) -> pd.DataFrame:
    date = pd.Timestamp(month)
    fiscal_month = (date.month - 6) % 12 + 1
    rows = []
    for kpi, value in (("Revenue", 100), ("Utilisation", 0.8)):
        rows.append(
            {
                "month_start": date,
                "node_id": "customer",
                "level": "L4",
                "calendar_month": date.month,
                "fiscal_month": fiscal_month,
                "months_to_fy_end": 12 - fiscal_month,
                "kpi": kpi,
                "actual_value": value,
                "budget_value": 200,
                "unrelated_kpi_future_actual": 999,
            }
        )
    return pd.DataFrame(rows)


def test_preparation_isolates_kpi_and_drops_other_features():
    actual = prepare_kpi_data(
        _observations("2024-05-01"),
        kpi="Revenue",
        partition="train",
    )
    assert actual["actual_value"].tolist() == [100]
    assert "budget_value" not in actual
    assert "unrelated_kpi_future_actual" not in actual
    assert "kpi" not in actual


def test_preparation_rejects_leakage_and_invalid_targets():
    with pytest.raises(ValueError, match="permitted monthly window"):
        prepare_kpi_data(_observations("2024-06-01"), kpi="Revenue", partition="train")
    frame = _observations("2024-05-01")
    frame.loc[frame["kpi"].eq("Utilisation"), "actual_value"] = 1.1
    with pytest.raises(ValueError, match="between zero and one"):
        prepare_kpi_data(frame, kpi="Utilisation", partition="train")
    with pytest.raises(ValueError, match="Duplicate"):
        prepare_kpi_data(pd.concat([frame, frame]), kpi="Revenue", partition="train")


def test_write_and_read_kpi_mltables(tmp_path):
    output = tmp_path / "revenue"
    paths = write_kpi_mltables(
        _observations("2024-05-01"),
        _observations("2024-06-01"),
        output,
        kpi="Revenue",
    )
    for name in ("train", "validation"):
        definition = yaml.safe_load((paths[name] / "MLTable").read_text())
        frame = pd.read_parquet(paths[name] / definition["paths"][0]["file"])
        assert frame["actual_value"].tolist() == [100]
    with pytest.raises(FileExistsError):
        write_kpi_mltables(
            _observations("2024-05-01"),
            _observations("2024-06-01"),
            output,
            kpi="Revenue",
        )


def test_new_validation_nodes_require_explicit_fallback(tmp_path):
    validation = _observations("2024-06-01").assign(node_id="new")
    with pytest.raises(ValueError, match="absent from training"):
        write_kpi_mltables(
            _observations("2024-05-01"),
            validation,
            tmp_path / "output",
            kpi="Revenue",
        )


def test_excluded_validation_nodes_are_listed_for_fallback(tmp_path):
    known = _observations("2024-06-01")
    validation = pd.concat([known, known.assign(node_id="new")])
    paths = write_kpi_mltables(
        _observations("2024-05-01"),
        validation,
        tmp_path / "output",
        kpi="Revenue",
        unseen_validation_nodes="exclude",
    )
    written = pd.read_parquet(paths["validation"] / "data.parquet")
    assert written["node_id"].tolist() == ["customer"]
    listed = (tmp_path / "output" / "excluded_validation_nodes.json").read_text()
    assert yaml.safe_load(listed) == ["new"]
    with pytest.raises(ValueError, match="No validation node"):
        write_kpi_mltables(
            _observations("2024-05-01"),
            known.assign(node_id="new"),
            tmp_path / "empty",
            kpi="Revenue",
            unseen_validation_nodes="exclude",
        )


def _job(**changes):
    arguments = dict(
        kpi="Revenue",
        level="L4",
        train_name="revenue-l4-train",
        train_version="1",
        validation_name="revenue-l4-validation",
        validation_version="1",
        compute_name="training-cluster",
        experiment_name="revenue-l4",
        forecasting=load_config(PROJECT / "config" / "forecasting.yaml"),
        timeout_minutes=120,
        trial_timeout_minutes=30,
        max_trials=10,
        max_concurrent_trials=2,
    )
    arguments.update(changes)
    return build_forecasting_job(**arguments)


def test_job_uses_pinned_isolated_assets_and_documented_forecasting_keys(tmp_path):
    job = _job()
    assert job["training_data"]["path"] == "azureml:revenue-l4-train:1"
    assert job["validation_data"]["path"] == "azureml:revenue-l4-validation:1"
    assert job["forecasting"] == {
        "time_column_name": "month_start",
        "time_series_id_column_names": ["node_id"],
        "forecast_horizon": 12,
        "frequency": "MS",
    }
    assert "test_data" not in job
    path = tmp_path / "job.yml"
    write_job_specification(job, path)
    assert yaml.safe_load(path.read_text()) == job
    with pytest.raises(FileExistsError):
        write_job_specification(job, path)


@pytest.mark.parametrize(
    "changes",
    [
        {"train_version": "latest"},
        {"validation_name": "revenue-l4-train", "validation_version": "1"},
        {"max_concurrent_trials": 11},
        {"trial_timeout_minutes": 121},
        {"train_name": "../../truth"},
    ],
)
def test_job_rejects_unsafe_assets_and_limits(changes):
    with pytest.raises(ValueError):
        _job(**changes)


def test_cli_prepares_kpi_training_assets(tmp_path):
    train = tmp_path / "train.parquet"
    validation = tmp_path / "validation.parquet"
    _observations("2024-05-01").to_parquet(train, index=False)
    _observations("2024-06-01").to_parquet(validation, index=False)
    output = tmp_path / "assets"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pwc_kpi_forecasting.cli",
            "prepare-automl-data",
            "--train",
            str(train),
            "--validation",
            str(validation),
            "--kpi",
            "Revenue",
            "--output",
            str(output),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    train_data = pd.read_parquet(output / "train" / "data.parquet")
    assert train_data["actual_value"].tolist() == [100]
