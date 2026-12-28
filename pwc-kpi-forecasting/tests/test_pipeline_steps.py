import json
import shutil
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from pwc_kpi_forecasting import cli, pipelines
from pwc_kpi_forecasting import pipeline_steps as steps
from pwc_kpi_forecasting.cli import _require_promotion_enabled
from pwc_kpi_forecasting.config import load_config
from pwc_kpi_forecasting.environment import load_environment
from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.pipeline_steps import KPIS, GateFailure, StepError
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook

FORECASTING = load_config("config/forecasting.yaml")
CANDIDATE, REFIT = "2025-05-01", "2026-11-01"


def _environment(name, **governance):
    config = load_environment(f"config/environments/{name}.yaml", overrides={})
    return config.model_copy(update={"governance": config.governance.model_copy(update=governance)})


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    generate_synthetic_workbook(
        root / "source.xlsx", profit_centres_per_line=1, customers_per_centre=2
    )
    ingest_workbook(
        root / "source.xlsx",
        root / "out",
        restricted_root=root / "restricted",
        rounding=FORECASTING.rounding_units(),
    )
    published = root / "out" / "processed"
    (published / "dataset.json").write_text('{"classification": "synthetic"}')
    return SimpleNamespace(published=published, truth=root / "restricted")


def _prepare(data, root, cutoff, bundle=None, environment="dev"):
    training = None if bundle else {kpi: root / "train" / kpi for kpi in KPIS}
    steps.prepare(
        dataset=data.published if hasattr(data, "published") else data,
        output=root / "prepared",
        training=training,
        bundle=bundle,
        cutoff=cutoff,
        environment=environment,
        forecasting=FORECASTING,
    )
    return root / "prepared"


def _predict(prepared, output, factor=1.0, drop=()):
    """A stub model: last year's value times ``factor``."""
    output.mkdir()
    history = pd.read_parquet(prepared / "history.parquet")
    for path in (prepared / "inputs").glob("*.parquet"):
        frame = pd.read_parquet(path)
        frame = frame[frame["actual_value"].isna()].assign(kpi=path.stem)
        frame["forecast"] = steps.seasonal_naive_forecast(history, frame) * factor
        frame = frame[~frame["node_id"].isin(drop)]
        frame[["node_id", "month_start", "kpi", "forecast"]].to_parquet(output / path.name)
    return output


def _train(data, root, cutoff, environment=None, approved=None, factor=1.0):
    prepared = _prepare(data, root, cutoff, environment=(environment or DEV).environment)
    models = {}
    for kpi in KPIS:
        models[kpi] = root / "models" / kpi
        models[kpi].mkdir(parents=True)
        (models[kpi] / "MLmodel").write_text(kpi)
    steps.finalise(
        prepared=prepared,
        predictions=_predict(prepared, root / "predictions", factor),
        output=root / "forecasts",
        environment=environment or DEV,
        forecasting=FORECASTING,
        origin="2026-12-03T00:00:00Z",
        model_version="test:1",
        models=models,
        bundle_output=root / "bundle",
        approved=approved,
    )
    return root / "bundle"


DEV = _environment("dev")


def test_training_definitions_pin_forecasting_configuration():
    image = "registry.azurecr.io/steps@sha256:" + "a" * 64
    common = dict(
        environment="dev",
        image=image,
        classification="synthetic",
        dataset_version="d1",
        cutoff=CANDIDATE,
        version="1",
        forecasting=FORECASTING,
    )
    train = pipelines.build_training(**common, forecast_origin="2026-12-03T00:00:00Z")
    comparison = pipelines.build_comparison(**common)
    option = f"--config-fingerprint {FORECASTING.fingerprint()}"
    assert option in train["jobs"]["prepare"]["command"]
    assert option in train["jobs"]["finalise"]["command"]
    assert option in comparison["jobs"]["prepare"]["command"]


@pytest.mark.parametrize(
    ("name", "extra"),
    [
        ("prepare", ["--dataset", "dataset", "--output", "out", "--cutoff", CANDIDATE]),
        (
            "prepare-comparison",
            [
                "--dataset",
                "dataset",
                "--output",
                "out",
                "--cutoff",
                CANDIDATE,
                "--training",
                "Revenue-L1=train",
            ],
        ),
        (
            "finalise",
            [
                "--prepared",
                "prepared",
                "--predictions",
                "predictions",
                "--output",
                "out",
                "--forecast-origin",
                "2026-12-03T00:00:00Z",
                "--model-version",
                "test:1",
            ],
        ),
    ],
)
def test_step_rejects_mismatched_submission_configuration(monkeypatch, name, extra):
    changed = FORECASTING.model_copy(
        update={"training": FORECASTING.training.model_copy(update={"cv_folds": 4})}
    )
    monkeypatch.setattr(cli, "load_config", lambda path: changed)
    args = cli._parser().parse_args(
        [
            f"step-{name}",
            "--environment",
            "dev",
            "--config-fingerprint",
            FORECASTING.fingerprint(),
            *extra,
        ]
    )
    with pytest.raises(StepError, match="different forecasting configurations"):
        cli._run_step(args)


def test_evaluation_rejects_missing_cold_start_baseline(monkeypatch):
    monthly = pd.DataFrame(
        {
            "node_id": ["new"],
            "kpi": ["Revenue"],
            "actual_value": [100.0],
            "forecast_value": [90.0],
            "budget_value": [95.0],
        }
    )
    monkeypatch.setattr(steps, "seasonal_naive_forecast", lambda history, frame: [float("nan")])
    with pytest.raises(StepError, match="baseline is missing"):
        steps.evaluate_forecasts(
            monthly,
            pd.DataFrame(),
            pd.Series({"new": "L4"}),
            model="candidate",
            window="holdout",
            tolerance=0.0,
            bias_limits=None,
        )


@pytest.mark.parametrize("missing", ["2026-10-01", "all"])
def test_fiscal_projection_does_not_publish_incomplete_actuals(missing):
    history = pd.DataFrame(
        [
            {
                "node_id": "customer",
                "kpi": kpi,
                "month_start": month,
                "actual_value": 1.0,
                "budget_fy_total": 12.0,
            }
            for kpi in KPIS
            for month in pd.date_range("2026-06-01", "2026-11-01", freq="MS")
        ]
    )
    monthly = pd.DataFrame(
        [
            {"node_id": "customer", "kpi": kpi, "month_start": month, "forecast_value": 1.0}
            for kpi in KPIS
            for month in pd.date_range("2026-12-01", "2027-05-01", freq="MS")
        ]
    )
    future = monthly.assign(budget_fy_total=12.0)
    if missing == "all":
        history = history[history["kpi"] != "Revenue"]
    else:
        history = history[
            ~((history["kpi"] == "Revenue") & (history["month_start"] == pd.Timestamp(missing)))
        ]
    result = steps.financial_year_projection(history, monthly, future).set_index("kpi")
    for kpi in ("Revenue", "DebtorDays"):
        assert pd.isna(result.loc[kpi, "ytd_actual"])
        assert pd.isna(result.loc[kpi, "projected_fy_actual"])
        assert pd.isna(result.loc[kpi, "projected_variance"])
    assert result.loc["Billings", "projected_fy_actual"] == 12.0


@pytest.fixture(scope="module")
def candidate(data, tmp_path_factory):
    return _train(data, tmp_path_factory.mktemp("candidate"), CANDIDATE)


@pytest.fixture(scope="module")
def refit(data, candidate, tmp_path_factory):
    return _train(data, tmp_path_factory.mktemp("refit"), REFIT, approved=candidate)


def _score(refit, prepared, root, **predict):
    steps.finalise(
        prepared=prepared,
        predictions=_predict(prepared, root / "predictions", **predict),
        output=root / "forecasts",
        environment=DEV,
        forecasting=FORECASTING,
        origin="2026-12-03T00:00:00Z",
        model_version="test:2",
        archive=root / "archive",
    )
    return root / "forecasts"


def test_later_actuals_never_reach_automl(data, tmp_path):
    prepared = _prepare(data, tmp_path, CANDIDATE)
    for kpi in KPIS:
        trained = pd.concat(
            pd.read_parquet(path) for path in (tmp_path / "train" / kpi).rglob("*.parquet")
        )
        assert trained["month_start"].max() == pd.Timestamp(CANDIDATE)
        inputs = pd.read_parquet(prepared / "inputs" / f"{kpi}.parquet")
        assert inputs["month_start"].min() > pd.Timestamp(CANDIDATE)
        assert inputs["actual_value"].isna().all()


def test_scoring_projects_the_year_and_the_holdout_can_be_evaluated(data, refit, tmp_path):
    prepared = _prepare(data, tmp_path, REFIT, bundle=refit)
    forecasts = _score(refit, prepared, tmp_path)
    assert (tmp_path / "archive" / "run.json").read_bytes() == (forecasts / "run.json").read_bytes()

    monthly = pd.read_parquet(forecasts / "monthly_kpi_forecast.parquet")
    levels = pd.read_parquet(prepared / "hierarchy.parquet").set_index("node_id")["level"]
    revenue = monthly[monthly["kpi"].eq("Revenue")]
    totals = revenue.groupby([revenue["node_id"].map(levels), "month_start"])["forecast_value"]
    totals = totals.sum().unstack(0)
    np.testing.assert_allclose(totals["L1"], totals["L4"])

    steps.evaluate_holdout(
        forecasts=forecasts,
        truth=data.truth,
        dataset=data.published,
        output=tmp_path / "report",
        environment=DEV,
    )
    summary = json.loads((tmp_path / "report" / "holdout_summary.json").read_text())
    assert summary["total"] == 24 and summary["coverage"] == 1

    with (forecasts / "monthly_kpi_forecast.parquet").open("ab") as handle:
        handle.write(b"x")
    with pytest.raises(StepError, match="changed after"):
        steps.evaluate_holdout(
            forecasts=forecasts,
            truth=data.truth,
            dataset=data.published,
            output=tmp_path / "again",
            environment=DEV,
        )


def test_missing_model_output_falls_back_and_low_coverage_blocks_publication(data, refit, tmp_path):
    prepared = _prepare(data, tmp_path, REFIT, bundle=refit)
    trained = json.loads((refit / "manifest.json").read_text())["trained_series"]["Revenue"]
    with pytest.raises(GateFailure):
        _score(refit, prepared, tmp_path, drop=trained[: len(trained) // 2])
    assert not (tmp_path / "forecasts" / "run.json").exists()
    assert not (tmp_path / "archive").exists()
    rejected = json.loads((tmp_path / "forecasts" / "rejected.json").read_text())
    assert "coverage:Revenue" in rejected["gate_failures"]
    monthly = pd.read_parquet(tmp_path / "forecasts" / "monthly_kpi_forecast.parquet")
    assert "seasonal_naive" in set(monthly["forecast_source"])
    assert monthly["forecast_value"].notna().all()


def test_dev_training_rejects_reconciliation_failure(data, tmp_path, monkeypatch):
    monkeypatch.setattr(steps, "_check_additivity", lambda monthly, levels: False)
    with pytest.raises(GateFailure):
        _train(data, tmp_path, CANDIDATE)
    assert not (tmp_path / "bundle").exists()
    assert not (tmp_path / "forecasts" / "run.json").exists()
    rejected = json.loads((tmp_path / "forecasts" / "rejected.json").read_text())
    assert "reconciliation" in rejected["gate_failures"]


def test_a_customer_that_leaves_during_the_horizon_is_reconciled(data, refit, tmp_path):
    dataset = tmp_path / "dataset"
    shutil.copytree(data.published, dataset)
    path = dataset / "score.mltable" / "score.parquet"
    frame = pd.read_parquet(path)
    leaver = frame.loc[frame["level"].eq("L4"), "node_id"].iloc[0]
    gone = frame["node_id"].eq(leaver) & (pd.to_datetime(frame["month_start"]) > "2027-02-01")
    frame[~gone].to_parquet(path)
    prepared = _prepare(dataset, tmp_path, REFIT, bundle=refit)
    monthly = pd.read_parquet(_score(refit, prepared, tmp_path) / "monthly_kpi_forecast.parquet")
    months = monthly[monthly["node_id"].eq(leaver)]["month_start"]
    assert months.max() == pd.Timestamp("2027-02-01")
    assert monthly[monthly["node_id"].eq("FIRM")]["month_start"].max() > months.max()


def test_stage_needs_approved_limits_and_rejects_a_poor_model(data, tmp_path):
    with pytest.raises(StepError, match="acceptance_tolerance"):
        _train(data, tmp_path / "a", CANDIDATE, environment=_environment("stage"))
    stage = _environment("stage", acceptance_tolerance=0.0, bias_limits=(-0.05, 0.05))
    with pytest.raises(GateFailure):
        _train(data, tmp_path / "b", CANDIDATE, environment=stage, factor=1.5)
    assert not (tmp_path / "b" / "bundle").exists()


def test_refit_needs_its_candidate_and_models_expire(data, refit, tmp_path):
    with pytest.raises(StepError, match="approved candidate"):
        _train(data, tmp_path / "a", REFIT)
    with pytest.raises(StepError, match="trained on months after"):
        _prepare(data, tmp_path / "b", CANDIDATE, bundle=refit)
    old = tmp_path / "old"
    shutil.copytree(refit, old)
    manifest = json.loads((old / "manifest.json").read_text())
    (old / "manifest.json").write_text(json.dumps(manifest | {"cutoff": "2026-06-01"}))
    with pytest.raises(StepError, match="refit it"):
        _prepare(data, tmp_path / "c", REFIT, bundle=old)


def test_only_the_approved_bundle_is_released(refit, tmp_path):
    with pytest.raises(StepError, match="prod does not accept synthetic"):
        steps.copy_release(
            source=refit, output=tmp_path / "a", environment="prod", expected_digest="0" * 64
        )
    source = tmp_path / "approved"
    shutil.copytree(refit, source)
    manifest = json.loads((source / "manifest.json").read_text())
    manifest |= {"classification": "approved", "gates_passed": True}
    (source / "manifest.json").write_text(json.dumps(manifest))
    digest = steps.bundle_digest(source)
    (source / "models" / "Revenue" / "MLmodel").write_text("tampered")
    with pytest.raises(StepError, match="not the approved digest"):
        steps.copy_release(
            source=source, output=tmp_path / "b", environment="prod", expected_digest=digest
        )
    assert not (tmp_path / "b").exists()
    (source / "models" / "Revenue" / "MLmodel").write_text("Revenue")
    steps.copy_release(
        source=source, output=tmp_path / "c", environment="prod", expected_digest=digest
    )
    assert steps.bundle_digest(tmp_path / "c") == digest


def test_release_requires_both_promotion_switches():
    environment = load_environment(
        "config/environments/dev.yaml",
        overrides={},
    )
    blocked = environment.model_copy(
        update={
            "governance": environment.governance.model_copy(update={"promotion_enabled": True}),
            "workflows": environment.workflows.model_copy(update={"promotion_enabled": False}),
        }
    )
    with pytest.raises(StepError, match="Promotion switches"):
        _require_promotion_enabled(blocked)


def test_an_incomplete_or_wrong_class_dataset_is_refused(data, tmp_path):
    with pytest.raises(StepError, match="prod does not accept synthetic"):
        _prepare(data, tmp_path / "a", CANDIDATE, environment="prod")
    dataset = tmp_path / "dataset"
    shutil.copytree(data.published, dataset)
    (dataset / "dataset.json").unlink()
    with pytest.raises(FileNotFoundError, match="completion marker"):
        _prepare(dataset, tmp_path / "b", CANDIDATE)


def _compare(data, root, cutoff="2024-05-01"):
    """Customer models are poor and profit centre models are exact, so middle-out must win."""
    training = {name: root / "train" / name for name in steps.COMPARISON_MODELS}
    steps.prepare_comparison(
        dataset=data.published,
        output=root / "prepared",
        training=training,
        cutoff=cutoff,
        environment="dev",
        forecasting=FORECASTING,
    )
    for name, path in training.items():
        trained = pd.read_parquet(path / "data.parquet")
        assert trained["month_start"].max() == pd.Timestamp(cutoff), name
    future = pd.read_parquet(root / "prepared" / "future.parquet")
    (root / "predictions").mkdir()
    for path in (root / "prepared" / "inputs").glob("*.parquet"):
        kpi, level = path.stem.split("-")
        frame = pd.read_parquet(path)
        assert frame["actual_value"].isna().all()
        truth = future[future["kpi"].eq(kpi)][["node_id", "month_start", "actual_value"]]
        frame = frame[["node_id", "month_start"]].merge(truth, on=["node_id", "month_start"])
        factor = 1.0 if level == "L3" else 1.4
        frame = frame.assign(forecast=frame["actual_value"] * factor, kpi=path.stem)
        frame.drop(columns="actual_value").to_parquet(root / "predictions" / path.name)
    steps.compare_strategies(
        prepared=root / "prepared",
        predictions=root / "predictions",
        output=root / "report",
        environment="dev",
    )
    return root / "report"


def test_reconcile_keeps_debt_components_internal():
    month = pd.Timestamp("2027-01-01")
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": "", "level": "L1"},
            {"node_id": "line", "parent_node_id": "firm", "level": "L2"},
            {"node_id": "pc", "parent_node_id": "line", "level": "L3"},
            {"node_id": "c1", "parent_node_id": "pc", "level": "L4"},
            {"node_id": "c2", "parent_node_id": "pc", "level": "L4"},
        ]
    )
    rows = []
    for customer, revenue, debt in (("c1", -50.0, 100.0), ("c2", 100.0, 10.0)):
        for kpi, value in (
            ("Revenue", revenue),
            ("DebtorDays", debt),
            ("ChargeableHours", 40.0),
            ("Utilisation", 0.5),
            ("GrossMargin", 20.0),
            ("Billings", revenue),
        ):
            rows.append({"node_id": customer, "kpi": kpi, "month_start": month, "forecast": value})
    reconciled, components = steps._reconcile(
        pd.DataFrame(rows), hierarchy, pd.Timestamp.now("UTC")
    )
    assert len(reconciled) == 30
    firm_weight = components[
        (components["node_id"] == "firm") & (components["kpi"] == "PositiveRevenueWeight")
    ]["value"]
    firm_debt = components[
        (components["node_id"] == "firm") & (components["kpi"] == "DebtorNumerator")
    ]["value"]
    assert firm_weight.item() == 100.0
    assert firm_debt.item() == 1000.0


def test_the_comparison_finds_the_best_strategy_without_test_data(data, tmp_path):
    output = _compare(data, tmp_path)
    result = json.loads((output / "recommendation.json").read_text())
    assert result.pop("cutoff") == "2024-05-01"
    assert set(result) == {"Revenue", "GrossMargin", "ChargeableHours", "Billings"}
    assert {choice["training_level"] for choice in result.values()} == {"L3"}
    report = pd.read_parquet(output / "strategy_comparison.parquet")
    # Four KPIs and levels, with four strategies and two baselines.
    assert len(report) == 4 * 4 * 6
    assert set(report["evaluation_window"]) == {"2024-06..2025-05"}
    middle = report[report["model"].eq("middle_out_profit_centre")].set_index(
        ["kpi", "hierarchy_level"]
    )
    assert middle.loc[("Revenue", "L1"), "wape"] < 1e-9


def test_bottom_up_is_kept_unless_another_strategy_is_clearly_better():
    rows = [
        {"kpi": "Revenue", "hierarchy_level": level, "model": model, "wape": wape}
        for level in steps.LEVELS
        for model, wape in {
            "budget": 0.2, "seasonal_naive": 0.1, "bottom_up": 0.0504, "top_down": 0.05,
            "middle_out_profit_centre": 0.06, "middle_out_line_of_service": 0.06,
        }.items()
    ]  # fmt: skip
    assert steps.recommend_strategies(pd.DataFrame(rows))["Revenue"]["strategy"] == "bottom_up"
    for row in rows:
        row["wape"] = 0.06 if row["model"] == "bottom_up" else row["wape"]
    assert steps.recommend_strategies(pd.DataFrame(rows))["Revenue"]["strategy"] == "top_down"


def test_shares_cover_new_leaving_and_negative_customers():
    months = pd.to_datetime(["2026-01-01", "2026-02-01"])
    history = pd.DataFrame(
        {"node_id": ["a", "b"], "month_start": pd.Timestamp("2025-12-01"), "actual_value": [30, -5]}
    )
    customers = pd.DataFrame(
        [(node, month, 10.0) for node in ("a", "b", "new") for month in months],
        columns=["node_id", "month_start", "budget_value"],
    )
    # "a" leaves after January.
    customers = customers[~(customers["node_id"].eq("a") & customers["month_start"].eq(months[1]))]
    parents = pd.Series({"a": "pc", "b": "pc", "new": "pc"})
    shares = steps.customer_shares(history, customers, parents, "L3")
    table = shares.pivot(index="node_id", columns="month_start", values="share").fillna(0)
    assert table[months[0]].to_dict() == {"a": 0.75, "b": 0.0, "new": 0.25}
    assert table[months[1]].to_dict() == {"a": 0.0, "b": 0.0, "new": 1.0}
    # With no usable weight the split is even, so nothing is lost.
    empty = steps.customer_shares(
        history.assign(actual_value=0.0), customers.assign(budget_value=0.0), parents, "L3"
    )
    np.testing.assert_allclose(empty.groupby("month_start")["share"].sum(), 1.0)


def test_a_middle_out_kpi_is_trained_and_scored_at_its_level(data, tmp_path, monkeypatch):
    kpis = dict(FORECASTING.kpis)
    kpis["Revenue"] = kpis["Revenue"].model_copy(update={"training_level": "L3"})
    monkeypatch.setitem(globals(), "FORECASTING", FORECASTING.model_copy(update={"kpis": kpis}))
    bundle = _train(data, tmp_path, CANDIDATE)
    prepared = tmp_path / "prepared"
    levels = pd.read_parquet(prepared / "hierarchy.parquet").set_index("node_id")["level"]
    trained = json.loads((bundle / "manifest.json").read_text())["trained_series"]
    assert set(levels[trained["Revenue"]]) == {"L3"}
    assert set(levels[trained["Billings"]]) == {"L4"}
    monthly = pd.read_parquet(tmp_path / "forecasts" / "monthly_kpi_forecast.parquet")
    model = pd.read_parquet(tmp_path / "predictions" / "Revenue.parquet")
    merged = model.merge(monthly, on=["node_id", "kpi", "month_start"])
    assert len(merged) == len(model)
    np.testing.assert_allclose(merged["forecast"], merged["forecast_value"])


def test_weighted_kpis_cannot_be_allocated():
    with pytest.raises(ValueError, match="customer level"):
        type(FORECASTING.kpis["Utilisation"])(
            unit="Ratio",
            aggregation="weighted_available_hours",
            experiment="x",
            training_level="L3",
        )
