from pathlib import Path

import pandas as pd
import pytest
import yaml
from openpyxl import load_workbook

from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook

PROJECT = Path(__file__).parents[1]


def test_synthetic_workbook_round_trips_without_future_actuals(tmp_path):
    workbook = tmp_path / "synthetic.xlsx"
    generate_synthetic_workbook(workbook, profit_centres_per_line=1, customers_per_centre=1)
    outputs = ingest_workbook(workbook, tmp_path / "data", restricted_root=tmp_path / "evaluator")

    hierarchy = pd.read_parquet(outputs["hierarchy"])
    assert hierarchy.groupby("level").size().to_dict() == {"L1": 1, "L2": 5, "L3": 5, "L4": 5}
    assert len(pd.read_parquet(outputs["train"])) == 16 * 6 * 36
    score = pd.read_parquet(outputs["score"])
    future = score[score["month_start"] > pd.Timestamp("2026-11-01")]
    assert len(future) == 16 * 6 * 6
    assert future["actual_value"].isna().all()
    truth = pd.read_parquet(outputs["holdout_truth"])
    assert len(truth) == len(future)
    assert truth["actual_value"].notna().all()
    assert outputs["holdout_truth"].parent.name == "evaluator"

    with pytest.raises(FileExistsError):
        generate_synthetic_workbook(workbook, profit_centres_per_line=1, customers_per_centre=1)
    loaded = load_workbook(workbook, read_only=True)
    assert loaded.sheetnames == [
        "Train",
        "Validation",
        "Test",
        "Score",
        "FY2027 Holdout Truth",
        "Hierarchy",
        "KPI Metadata",
    ]
    loaded.close()


def test_environment_templates_match_and_keep_cloud_actions_disabled():
    templates = {}
    for environment in ("dev", "stage", "prod"):
        with (PROJECT / "config" / "environments" / f"{environment}.yaml").open() as handle:
            templates[environment] = yaml.safe_load(handle)
        config = templates[environment]
        assert config["environment"] == environment
        assert config["oidc"]["github_environment"] == environment
        assert config["data"]["holdout_access"] == "evaluator_only"
        assert not config["automl"]["enabled"]
        assert not config["governance"]["promotion_enabled"]
        assert not any(
            value for key, value in config["workflows"].items() if key.endswith("_enabled")
        )
    for environment in ("stage", "prod"):
        assert templates[environment].keys() == templates["dev"].keys()
        for section in ("azure", "network", "data", "automl", "oidc", "governance", "workflows"):
            assert templates[environment][section].keys() == templates["dev"][section].keys()
