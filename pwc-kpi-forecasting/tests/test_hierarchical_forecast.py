import subprocess
import sys

import pandas as pd
import pytest

from pwc_kpi_forecasting.hierarchical_forecast import reconcile_customer_forecasts


def _inputs():
    hierarchy = pd.DataFrame(
        [
            {"node_id": "firm", "parent_node_id": None, "level": "L1"},
            {"node_id": "line", "parent_node_id": "firm", "level": "L2"},
            {"node_id": "pc", "parent_node_id": "line", "level": "L3"},
            {"node_id": "c1", "parent_node_id": "pc", "level": "L4"},
            {"node_id": "c2", "parent_node_id": "pc", "level": "L4"},
        ]
    )
    values = {
        "c1": {
            "Revenue": 100,
            "GrossMargin": 40,
            "Billings": 90,
            "ChargeableHours": 40,
            "Utilisation": 0.5,
            "DebtorDays": 30,
        },
        "c2": {
            "Revenue": 300,
            "GrossMargin": 120,
            "Billings": 280,
            "ChargeableHours": 60,
            "Utilisation": 0.75,
            "DebtorDays": 60,
        },
    }
    common = {
        "month_start": pd.Timestamp("2027-01-01"),
        "forecast_origin": pd.Timestamp("2026-12-01", tz="UTC"),
    }
    forecasts = pd.DataFrame(
        [
            {"node_id": node, **common, "kpi": kpi, "forecast": value}
            for node, kpis in values.items()
            for kpi, value in kpis.items()
        ]
    )
    available = pd.DataFrame(
        [
            {"node_id": "c1", **common, "available_hours": 80},
            {"node_id": "c2", **common, "available_hours": 80},
        ]
    )
    return forecasts, available, hierarchy


def test_reconciles_all_six_kpis_at_all_levels_with_correct_weights():
    forecasts, available, hierarchy = _inputs()
    actual = reconcile_customer_forecasts(forecasts, available, hierarchy)
    assert len(actual) == 5 * 6
    for node in ("firm", "line", "pc"):
        row = actual[actual["node_id"].eq(node)].set_index("kpi")["forecast"]
        assert row["Revenue"] == 400
        assert row["ChargeableHours"] == 100
        assert row["Utilisation"] == pytest.approx(0.625)
        assert row["DebtorDays"] == pytest.approx(52.5)


def test_rejects_missing_or_duplicate_forecasts():
    forecasts, available, hierarchy = _inputs()
    with pytest.raises(ValueError, match="all six"):
        reconcile_customer_forecasts(forecasts.iloc[:-1], available, hierarchy)
    with pytest.raises(ValueError, match="duplicate"):
        reconcile_customer_forecasts(
            pd.concat([forecasts, forecasts.iloc[:1]]), available, hierarchy
        )
    with pytest.raises(ValueError, match="Available-hours coverage"):
        reconcile_customer_forecasts(forecasts, available.iloc[:1], hierarchy)


def test_rejects_inconsistent_utilisation_and_undefined_revenue_weights():
    forecasts, available, hierarchy = _inputs()
    incorrect = forecasts.copy()
    incorrect.loc[incorrect["kpi"].eq("Utilisation"), "forecast"] = 0.2
    with pytest.raises(ValueError, match="does not match"):
        reconcile_customer_forecasts(incorrect, available, hierarchy)
    negative = forecasts.copy()
    negative.loc[negative["kpi"].eq("Revenue"), "forecast"] = -1
    with pytest.raises(ValueError, match="Negative revenue"):
        reconcile_customer_forecasts(negative, available, hierarchy)
    zero = forecasts.copy()
    zero.loc[zero["kpi"].eq("Revenue"), "forecast"] = 0
    with pytest.raises(ValueError, match="undefined"):
        reconcile_customer_forecasts(zero, available, hierarchy)


def test_zero_revenue_customer_does_not_contribute_to_parent_debtor_days():
    forecasts, available, hierarchy = _inputs()
    forecasts.loc[forecasts["node_id"].eq("c1") & forecasts["kpi"].eq("Revenue"), "forecast"] = 0
    result = reconcile_customer_forecasts(forecasts, available, hierarchy)
    firm = result[(result["node_id"] == "firm") & (result["kpi"] == "DebtorDays")]
    assert firm.iloc[0]["forecast"] == pytest.approx(60)


def test_approved_policies_handle_values_that_defaults_reject(caplog):
    forecasts, available, hierarchy = _inputs()
    forecasts["forecast"] = forecasts["forecast"].astype(float)
    kpi, node = forecasts["kpi"], forecasts["node_id"]
    forecasts.loc[kpi.eq("Utilisation"), "forecast"] = 0.2
    forecasts.loc[kpi.eq("Revenue") & node.eq("c1"), "forecast"] = -50

    def firm(**policies):
        result = reconcile_customer_forecasts(forecasts, available, hierarchy, **policies)
        return result[result["node_id"].eq("firm")].set_index("kpi")["forecast"]

    with pytest.raises(ValueError, match="does not match"):
        firm(negative_revenue_policy="zero_weight")
    with pytest.raises(ValueError, match="Negative revenue"):
        firm(utilisation_policy="derive")
    approved = {"utilisation_policy": "derive", "negative_revenue_policy": "zero_weight"}
    row = firm(**approved)
    assert row["Revenue"] == 250
    assert row["Utilisation"] == pytest.approx(0.625)
    assert row["DebtorDays"] == pytest.approx(60)
    assert {(r.issue_code, r.issue_count) for r in caplog.records} == {
        ("utilisation_derived", 2),
        ("negative_revenue_zero_weight", 1),
    }

    forecasts.loc[kpi.eq("Revenue"), "forecast"] = -1
    with pytest.raises(ValueError, match="undefined"):
        firm(**approved)
    row = firm(**approved, undefined_debtor_days_policy="null")
    assert pd.isna(row["DebtorDays"]) and row["Revenue"] == -2


def test_forecast_origins_are_kept_separate():
    forecasts, available, hierarchy = _inputs()
    second = forecasts.copy()
    second["forecast_origin"] += pd.Timedelta(days=7)
    second.loc[second["kpi"].eq("Revenue"), "forecast"] *= 2
    extra = available.copy()
    extra["forecast_origin"] += pd.Timedelta(days=7)
    result = reconcile_customer_forecasts(
        pd.concat([forecasts, second]),
        pd.concat([available, extra]),
        hierarchy,
    )
    revenues = result[(result["node_id"] == "firm") & (result["kpi"] == "Revenue")]
    assert revenues["forecast"].tolist() == [400, 800]


def test_cli_writes_reconciled_parquet_without_overwriting(tmp_path):
    forecasts, available, hierarchy = _inputs()
    inputs = []
    for name, frame in (
        ("forecasts", forecasts),
        ("available", available),
        ("hierarchy", hierarchy),
    ):
        path = tmp_path / f"{name}.parquet"
        frame.to_parquet(path, index=False)
        inputs.append(path)
    output = tmp_path / "output.parquet"
    command = [
        sys.executable,
        "-m",
        "pwc_kpi_forecasting.cli",
        "reconcile-forecasts",
        "--forecasts",
        str(inputs[0]),
        "--available-hours",
        str(inputs[1]),
        "--hierarchy",
        str(inputs[2]),
        "--output",
        str(output),
    ]
    subprocess.run(command, check=True, capture_output=True, text=True)
    assert len(pd.read_parquet(output)) == 30
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode != 0
    assert "FileExistsError" in result.stderr
