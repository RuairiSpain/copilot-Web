from pathlib import Path

import pandas as pd
import pytest

from pwc_kpi_forecasting.config import load_config, load_evaluation_config
from pwc_kpi_forecasting.customer_lifecycle import customer_lifecycle
from pwc_kpi_forecasting.evaluation import baseline_acceptance, rolling_origin_backtest, wape
from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.models import seasonal_naive
from pwc_kpi_forecasting.pipeline_steps import financial_year_projection
from pwc_kpi_forecasting.projections import project_additive_fy
from pwc_kpi_forecasting.reconciliation import (
    bottom_up_additive,
    top_down_allocate,
    weighted_debtor_days,
    weighted_utilisation,
)
from pwc_kpi_forecasting.validation import (
    validate_hierarchy,
    validate_observation_hierarchy,
    validate_training_cutoff,
    validate_weighted_reconciliation,
)

PROJECT = Path(__file__).parents[1]


def test_config_loads_all_kpis():
    config = load_config(PROJECT / "config" / "forecasting.yaml")
    assert config.forecast_horizon == 12
    assert config.kpis["Utilisation"].aggregation == "weighted_available_hours"


def test_evaluation_config_contains_all_24_baselines():
    config = load_evaluation_config(PROJECT / "config" / "evaluation.yaml")
    assert sum(len(levels) for levels in config.benchmarks.values()) == 24
    assert config.baseline_comparison_tolerance is None


def test_training_rejects_validation_or_later_months():
    frame = pd.DataFrame({"month_start": ["2024-05-01", "2024-06-01"]})
    with pytest.raises(ValueError, match="after 2024-05-01"):
        validate_training_cutoff(frame)


def test_hierarchy_detects_missing_parent_and_level_jump():
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": None, "level": "L1"},
            {"node_id": "customer", "parent_node_id": "firm", "level": "L4"},
        ]
    )
    codes = {issue.code for issue in validate_hierarchy(hierarchy)}
    assert "invalid_parent_level" in codes


def test_observation_hierarchy_rejects_mismatched_parent():
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": None, "level": "L1"},
            {"node_id": "line", "parent_node_id": "firm", "level": "L2"},
        ]
    )
    observations = pd.DataFrame([{"node_id": "line", "parent_node_id": "wrong", "level": "L2"}])
    issues = validate_observation_hierarchy(observations, hierarchy)
    assert [issue.code for issue in issues] == ["observation_parent_mismatch"]


def test_bottom_up_sums_leaf_forecasts_to_every_parent():
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": None},
            {"node_id": "service", "parent_node_id": "firm"},
            {"node_id": "pc1", "parent_node_id": "service"},
            {"node_id": "c1", "parent_node_id": "pc1"},
            {"node_id": "c2", "parent_node_id": "pc1"},
        ]
    )
    leaves = pd.DataFrame(
        [
            {"node_id": "c1", "kpi": "Revenue", "month_start": "2027-01-01", "forecast": 10.0},
            {"node_id": "c2", "kpi": "Revenue", "month_start": "2027-01-01", "forecast": 15.0},
        ]
    )
    result = bottom_up_additive(leaves, hierarchy).set_index("node_id")["forecast"]
    assert result.to_dict() == {"c1": 10.0, "c2": 15.0, "pc1": 25.0, "service": 25.0, "firm": 25.0}


def test_weighted_kpis_and_zero_denominators():
    assert weighted_utilisation(pd.Series([40, 30]), pd.Series([0.5, 0.75])) == pytest.approx(
        7 / 12
    )
    assert weighted_debtor_days(pd.Series([30, 60]), pd.Series([100, 300])) == pytest.approx(52.5)
    assert pd.isna(weighted_utilisation(pd.Series([0]), pd.Series([0])))
    assert pd.isna(weighted_debtor_days(pd.Series([30]), pd.Series([0])))
    with pytest.raises(ValueError, match="zero utilisation"):
        weighted_utilisation(pd.Series([1]), pd.Series([0]))


def test_weighted_reconciliation_flags_incorrect_parent_rate():
    hierarchy = pd.DataFrame(
        [
            {"node_id": "p", "parent_node_id": None, "level": "L1"},
            {"node_id": "c1", "parent_node_id": "p", "level": "L2"},
            {"node_id": "c2", "parent_node_id": "p", "level": "L2"},
        ]
    )
    observations = pd.DataFrame(
        [
            {"node_id": "p", "kpi": "Utilisation", "actual_value": 0.9},
            {"node_id": "p", "kpi": "DebtorDays", "actual_value": 100 / 3},
            {"node_id": "c1", "kpi": "Utilisation", "actual_value": 0.5},
            {"node_id": "c1", "kpi": "ChargeableHours", "actual_value": 40},
            {"node_id": "c1", "kpi": "DebtorDays", "actual_value": 20},
            {"node_id": "c1", "kpi": "Revenue", "actual_value": 10},
            {"node_id": "c2", "kpi": "Utilisation", "actual_value": 0.75},
            {"node_id": "c2", "kpi": "ChargeableHours", "actual_value": 60},
            {"node_id": "c2", "kpi": "DebtorDays", "actual_value": 40},
            {"node_id": "c2", "kpi": "Revenue", "actual_value": 20},
        ]
    )
    observations["month_start"] = pd.Timestamp("2025-01-01")

    issues = validate_weighted_reconciliation(observations, hierarchy)

    assert [issue.code for issue in issues] == ["weighted_utilisation_reconciliation"]


def test_top_down_requires_shares_to_sum_to_one():
    forecasts = pd.DataFrame([{"parent_node_id": "p", "forecast": 100.0}])
    shares = pd.DataFrame([{"parent_node_id": "p", "node_id": "c", "share": 0.7}])
    with pytest.raises(ValueError, match="sum to one"):
        top_down_allocate(forecasts, shares)


def test_baseline_acceptance_uses_better_baseline():
    assert baseline_acceptance(0.08, 0.10, 0.09)
    assert not baseline_acceptance(0.095, 0.10, 0.09)
    assert not baseline_acceptance(0.09, 0.10, 0.09)
    assert wape(pd.Series([10, 20]), pd.Series([11, 18])) == pytest.approx(3 / 30)


def test_seasonal_naive_repeats_most_recent_season():
    history = pd.DataFrame(
        {
            "month_start": pd.date_range("2023-01-01", periods=24, freq="MS"),
            "actual_value": range(24),
        }
    )
    forecast = seasonal_naive(history, pd.date_range("2025-01-01", periods=13, freq="MS"))
    assert forecast.iloc[0] == 12
    assert forecast.iloc[12] == 12


def test_rolling_origin_does_not_pass_future_actuals_to_predictor():
    history = pd.DataFrame(
        {
            "month_start": pd.date_range("2024-01-01", periods=4, freq="MS"),
            "actual_value": [1, 2, 3, 4],
            "budget_value": [10, 10, 10, 10],
        }
    )

    def predictor(past, future):
        assert "actual_value" not in future.columns
        return pd.Series([past["actual_value"].iloc[-1]] * len(future))

    result = rolling_origin_backtest(history, predictor, [pd.Timestamp("2024-03-01")], horizon=2)
    assert result["forecast"].tolist() == [2, 2]


def test_customer_lifecycle_is_limited_to_the_as_of_cutoff():
    observations = pd.DataFrame(
        {
            "l4_customer": ["C1", "C1", "C1"],
            "kpi": ["Revenue"] * 3,
            "month_start": pd.date_range("2025-01-01", periods=3, freq="MS"),
            "actual_value": [1, 2, 999],
        }
    )
    lifecycle = customer_lifecycle(observations, "2025-02-01")
    assert lifecycle.iloc[0]["observed_months"] == 2
    assert lifecycle.iloc[0]["last_observed"] == pd.Timestamp("2025-02-01")


def test_mixed_actual_forecast_debt_days_use_both_component_aggregates():
    history_month = pd.Timestamp("2026-12-01")
    forecast_month = pd.Timestamp("2027-05-01")
    history = pd.DataFrame(
        [
            {"node_id": "P", "kpi": "Revenue", "month_start": history_month, "actual_value": 100.0},
            {
                "node_id": "P",
                "kpi": "DebtorDays",
                "month_start": history_month,
                "actual_value": 10.0,
            },
        ]
    )
    monthly = pd.DataFrame(
        [
            {
                "node_id": "P",
                "kpi": "Revenue",
                "month_start": forecast_month,
                "forecast_value": 50.0,
            },
            {
                "node_id": "P",
                "kpi": "DebtorDays",
                "month_start": forecast_month,
                "forecast_value": 100.0,
            },
            {
                "node_id": "P",
                "kpi": "PositiveRevenueWeight",
                "month_start": forecast_month,
                "forecast_value": 50.0,
            },
            {
                "node_id": "P",
                "kpi": "DebtorNumerator",
                "month_start": forecast_month,
                "forecast_value": 5000.0,
            },
        ]
    )
    future = monthly.rename(columns={"forecast_value": "value"}).assign(budget_fy_total=None)
    result = financial_year_projection(history, monthly, future)
    debt = result[(result["node_id"] == "P") & (result["kpi"] == "DebtorDays")]
    assert debt["projected_fy_actual"].notna().all()
    assert debt["projected_fy_actual"].iloc[0] == pytest.approx((1000.0 + 5000.0) / (100.0 + 50.0))


def test_historical_parent_debt_uses_positive_child_revenue():
    month = pd.Timestamp("2026-12-01")
    history = pd.DataFrame(
        [
            {"node_id": "c1", "kpi": "Revenue", "month_start": month, "actual_value": 100.0},
            {"node_id": "c1", "kpi": "DebtorDays", "month_start": month, "actual_value": 10.0},
            {"node_id": "c2", "kpi": "Revenue", "month_start": month, "actual_value": -50.0},
            {"node_id": "c2", "kpi": "DebtorDays", "month_start": month, "actual_value": 100.0},
        ]
    )
    monthly = pd.DataFrame(
        [
            {
                "node_id": "P",
                "kpi": "DebtorDays",
                "month_start": pd.Timestamp("2027-05-01"),
                "forecast_value": 100.0,
            },
            {
                "node_id": "P",
                "kpi": "Revenue",
                "month_start": pd.Timestamp("2027-05-01"),
                "forecast_value": 50.0,
            },
            {
                "node_id": "P",
                "kpi": "PositiveRevenueWeight",
                "month_start": pd.Timestamp("2027-05-01"),
                "forecast_value": 50.0,
            },
            {
                "node_id": "P",
                "kpi": "DebtorNumerator",
                "month_start": pd.Timestamp("2027-05-01"),
                "forecast_value": 5000.0,
            },
        ]
    )
    hierarchy = pd.DataFrame(
        [
            {"node_id": "P", "parent_node_id": "", "level": "L1"},
            {"node_id": "line", "parent_node_id": "P", "level": "L2"},
            {"node_id": "pc", "parent_node_id": "line", "level": "L3"},
            {"node_id": "c1", "parent_node_id": "pc", "level": "L4"},
            {"node_id": "c2", "parent_node_id": "pc", "level": "L4"},
        ]
    )
    future = monthly.rename(columns={"forecast_value": "value"}).assign(budget_fy_total=None)
    result = financial_year_projection(history, monthly, future, hierarchy=hierarchy)
    debt = result[(result["node_id"] == "P") & (result["kpi"] == "DebtorDays")]
    assert debt["projected_fy_actual"].notna().any()
    assert debt["projected_fy_actual"].iloc[0] == pytest.approx(40.0)


def test_annual_debt_days_preserve_positive_revenue_components():
    month = pd.Timestamp("2027-05-01")
    history = pd.DataFrame(
        [
            {"node_id": "P", "kpi": "DebtorDays", "month_start": month, "actual_value": 10.0},
            {"node_id": "P", "kpi": "Revenue", "month_start": month, "actual_value": 50.0},
        ]
    )
    monthly = pd.DataFrame(
        [
            {"node_id": "P", "kpi": "DebtorDays", "month_start": month, "forecast_value": 10.0},
            {"node_id": "P", "kpi": "Revenue", "month_start": month, "forecast_value": 50.0},
            {
                "node_id": "P",
                "kpi": "PositiveRevenueWeight",
                "month_start": month,
                "forecast_value": 150.0,
            },
            {
                "node_id": "P",
                "kpi": "DebtorNumerator",
                "month_start": month,
                "forecast_value": 8250.0,
            },
        ]
    )
    future = monthly.rename(columns={"forecast_value": "value"}).assign(budget_fy_total=None)
    result = financial_year_projection(history, monthly, future)
    debt = result[(result["node_id"] == "P") & (result["kpi"] == "DebtorDays")]
    assert debt["projected_fy_actual"].notna().any()
    assert debt["projected_fy_actual"].iloc[0] == pytest.approx(43.75)


def test_additive_financial_year_projection():
    result = project_additive_fy(80, 30, 100)
    assert result["projected_fy_actual"] == 110
    assert result["projected_variance"] == 10


def test_financial_year_projection_retains_actual_only_nodes_and_marks_unknown_utilisation():
    months = pd.to_datetime(["2026-12-01", "2027-05-01"])
    history = pd.DataFrame(
        [
            {"node_id": "C1", "kpi": "Revenue", "month_start": months[0], "actual_value": 100.0},
            {
                "node_id": "C1",
                "kpi": "ChargeableHours",
                "month_start": months[0],
                "actual_value": 0.0,
            },
            {"node_id": "C1", "kpi": "Utilisation", "month_start": months[0], "actual_value": 0.0},
            {"node_id": "C0", "kpi": "Revenue", "month_start": months[0], "actual_value": 50.0},
        ]
    )
    monthly = pd.DataFrame(
        [
            {
                "node_id": "C1",
                "kpi": "ChargeableHours",
                "month_start": months[1],
                "forecast_value": 100.0,
            },
            {
                "node_id": "C1",
                "kpi": "Utilisation",
                "month_start": months[1],
                "forecast_value": 0.5,
            },
            {"node_id": "C2", "kpi": "Revenue", "month_start": months[1], "forecast_value": 25.0},
        ]
    )
    future = monthly.rename(columns={"forecast_value": "value"}).assign(
        month_start=months[1], budget_fy_total=None
    )
    result = financial_year_projection(history, monthly, future)

    c1 = result[(result["node_id"] == "C1") & (result["kpi"] == "Utilisation")]
    assert not c1.empty
    assert pd.isna(c1["projected_fy_actual"]).all()
    assert "C0" in set(result["node_id"])


def test_workbook_ingestion_keeps_holdout_restricted(tmp_path):
    workbook = tmp_path / "synthetic.xlsx"
    data_root = tmp_path / "data"
    _write_synthetic_workbook(workbook)

    outputs = ingest_workbook(workbook, data_root, restricted_root=tmp_path / "evaluator")

    assert outputs["holdout_truth"].parent == tmp_path / "evaluator"
    assert not (data_root / "processed" / "holdout_truth.parquet").exists()
    assert (data_root / "processed" / "train.mltable" / "MLTable").exists()
    assert len(pd.read_parquet(outputs["holdout_truth"])) == 6 * 6 * 5


def _write_synthetic_workbook(path: Path) -> None:
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": None, "level": "L1"},
            {"node_id": "ins", "parent_node_id": "firm", "level": "L2"},
            {"node_id": "pc1", "parent_node_id": "ins", "level": "L3"},
            {"node_id": "c1", "parent_node_id": "pc1", "level": "L4"},
            {"node_id": "c2", "parent_node_id": "pc1", "level": "L4"},
        ]
    )
    kpi_values = {
        "Revenue": {"firm": 30, "ins": 30, "pc1": 30, "c1": 10, "c2": 20},
        "GrossMargin": {"firm": 10, "ins": 10, "pc1": 10, "c1": 4, "c2": 6},
        "ChargeableHours": {"firm": 100, "ins": 100, "pc1": 100, "c1": 40, "c2": 60},
        "Billings": {"firm": 100, "ins": 100, "pc1": 100, "c1": 50, "c2": 50},
        "Utilisation": {"firm": 0.625, "ins": 0.625, "pc1": 0.625, "c1": 0.5, "c2": 0.75},
        "DebtorDays": {"firm": 100 / 3, "ins": 100 / 3, "pc1": 100 / 3, "c1": 20, "c2": 40},
    }
    units = {
        "Revenue": "EUR",
        "GrossMargin": "EUR",
        "ChargeableHours": "Hours",
        "Billings": "EUR",
        "Utilisation": "Ratio",
        "DebtorDays": "Days",
    }
    hierarchy_rows = hierarchy.set_index("node_id").to_dict("index")
    hierarchy_columns = {
        "firm": ("Firm", "INS", "PC-1", ""),
        "ins": ("Firm", "INS", "PC-1", ""),
        "pc1": ("Firm", "INS", "PC-1", ""),
        "c1": ("Firm", "INS", "PC-1", "C-1"),
        "c2": ("Firm", "INS", "PC-1", "C-2"),
    }

    def observations(
        dates: pd.DatetimeIndex, blank_after: pd.Timestamp | None = None
    ) -> pd.DataFrame:
        rows = []
        for date in dates:
            fiscal_month = (date.month - 6) % 12 + 1
            fiscal_year = date.year + (date.month >= 6)
            for node, metadata in hierarchy_rows.items():
                firm, line, profit_centre, customer = hierarchy_columns[node]
                for kpi, values in kpi_values.items():
                    actual = values[node]
                    if blank_after is not None and date > blank_after:
                        actual = None
                    rows.append(
                        {
                            "month_start": date,
                            "fiscal_year": fiscal_year,
                            "fiscal_month": fiscal_month,
                            "months_to_fy_end": 12 - fiscal_month,
                            "calendar_month": date.month,
                            "level": metadata["level"],
                            "node_id": node,
                            "parent_node_id": metadata["parent_node_id"],
                            "l1_firm": firm,
                            "l2_line_of_service": line,
                            "l3_profit_centre": profit_centre,
                            "l4_customer": customer,
                            "customer_sector": "synthetic",
                            "kpi": kpi,
                            "unit": units[kpi],
                            "series_id": f"{node}-{kpi}",
                            "budget_value": values[node],
                            "budget_fy_total": values[node] * 12,
                            "actual_value": actual,
                        }
                    )
        return pd.DataFrame(rows)

    periods = {
        "Train": pd.date_range("2021-06-01", "2024-05-01", freq="MS"),
        "Validation": pd.date_range("2024-06-01", "2025-05-01", freq="MS"),
        "Test": pd.date_range("2025-06-01", "2026-05-01", freq="MS"),
        "Score": pd.date_range("2026-06-01", "2027-05-01", freq="MS"),
        "FY2027 Holdout Truth": pd.date_range("2026-12-01", "2027-05-01", freq="MS"),
    }
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for sheet_name, dates in periods.items():
            cutoff = pd.Timestamp("2026-11-01") if sheet_name == "Score" else None
            observations(dates, cutoff).to_excel(writer, sheet_name=sheet_name, index=False)
        hierarchy.to_excel(writer, sheet_name="Hierarchy", index=False)
        pd.DataFrame([{"kpi": kpi, "unit": unit} for kpi, unit in units.items()]).to_excel(
            writer, sheet_name="KPI Metadata", index=False
        )
