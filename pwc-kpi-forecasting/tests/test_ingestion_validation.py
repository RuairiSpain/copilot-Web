import logging
import os
import shutil
import stat

import numpy as np
import pandas as pd
import pytest

from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.synthetic import generate_synthetic_workbook
from pwc_kpi_forecasting.validation import (
    DataValidationError,
    validate_additive_reconciliation,
    validate_hierarchy,
    validate_observations,
    validate_weighted_reconciliation,
)


@pytest.fixture(scope="module")
def workbook(tmp_path_factory):
    return generate_synthetic_workbook(
        tmp_path_factory.mktemp("source") / "source.xlsx",
        profit_centres_per_line=1,
        customers_per_centre=2,
    )


@pytest.fixture(scope="module")
def sheets(workbook):
    return pd.read_excel(workbook, sheet_name=None)


@pytest.fixture
def month(sheets):
    train = sheets["Train"]
    return train[train["month_start"].eq(train["month_start"].min())].copy()


def _codes(issues, severity="error"):
    return {issue.code: issue.count for issue in issues if issue.severity == severity}


def _rows(frame, node, *kpis):
    return frame["node_id"].eq(node) & frame["kpi"].isin(kpis)


@pytest.mark.parametrize("decimals", [1, 2, 3])
def test_source_rounding_is_tolerated_but_larger_errors_are_not(month, sheets, decimals):
    hierarchy = sheets["Hierarchy"]
    month["actual_value"] = month["actual_value"].round(decimals)
    unit = 10.0**-decimals
    assert not _codes(validate_additive_reconciliation(month, hierarchy, unit))
    assert not _codes(validate_weighted_reconciliation(month, hierarchy, unit))

    month.loc[_rows(month, "FIRM", "Revenue"), "actual_value"] += 10 * unit
    month.loc[_rows(month, "FIRM", "Utilisation"), "actual_value"] -= 0.2
    month.loc[_rows(month, "FIRM", "DebtorDays"), "actual_value"] += 5
    assert _codes(validate_additive_reconciliation(month, hierarchy, unit)) == {
        "additive_reconciliation": 1
    }
    assert _codes(validate_weighted_reconciliation(month, hierarchy, unit)) == {
        "weighted_utilisation_reconciliation": 1,
        "weighted_debtor_days_reconciliation": 1,
    }


def test_missing_levels_cannot_pass_reconciliation(month, sheets):
    hierarchy = sheets["Hierarchy"]
    no_customers = month[month["level"].ne("L4")]
    assert _codes(validate_additive_reconciliation(no_customers, hierarchy)) == {
        "additive_children_missing": 5 * 4
    }
    assert _codes(validate_weighted_reconciliation(no_customers, hierarchy)) == {
        "weighted_children_missing": 5 * 2
    }
    no_centres = month[month["level"].ne("L3")]
    assert _codes(validate_additive_reconciliation(no_centres, hierarchy)) == {
        "additive_parent_missing": 5 * 4,
        "additive_children_missing": 5 * 4,
    }


@pytest.mark.parametrize(
    ("kpis", "value", "expected", "severity"),
    [
        (("Revenue",), np.nan, "invalid_debtor_days_weights", "error"),
        (("Revenue",), -1.0, "negative_revenue_weights", "error"),
        (("Utilisation",), np.nan, "invalid_utilisation_weights", "error"),
        (("Utilisation", "ChargeableHours"), 0.0, "weighted_utilisation_unverifiable", "warning"),
    ],
)
def test_unusual_customer_weights_are_reported_not_raised(
    month, sheets, kpis, value, expected, severity
):
    customer = month.loc[month["level"].eq("L4"), "node_id"].iloc[0]
    month.loc[_rows(month, customer, *kpis), "actual_value"] = value
    issues = validate_weighted_reconciliation(month, sheets["Hierarchy"])
    assert _codes(issues, severity)[expected] == 1


def test_observation_values_and_identifiers_are_strict(month):
    assert not _codes(validate_observations(month))
    month["actual_value"] = month["actual_value"].astype(object)
    month.iloc[4, month.columns.get_loc("actual_value")] = "0.5"
    assert not _codes(validate_observations(month))

    for column, value in (
        ("kpi", "revenue"),
        ("fiscal_year", 1900),
        ("actual_value", np.inf),
        ("node_id", " "),
    ):
        broken = month.copy()
        broken[column] = broken[column].astype(object)
        broken.iloc[0, broken.columns.get_loc(column)] = value
        assert _codes(validate_observations(broken)), column
    assert _codes(validate_observations(month.assign(contact_email="private@example.invalid")))


def test_unprintable_node_identifiers_are_rejected():
    hierarchy = pd.DataFrame([{"node_id": "firm\r\nBcc: x", "parent_node_id": None, "level": "L1"}])
    assert "invalid_node_id" in _codes(validate_hierarchy(hierarchy))


def _with_sheet(source, target, sheet, change):
    shutil.copy(source, target)
    frame = change(pd.read_excel(source, sheet_name=sheet))
    with pd.ExcelWriter(target, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
        frame.to_excel(writer, sheet_name=sheet, index=False)
    return target


def test_only_approved_columns_reach_the_published_root(workbook, tmp_path, caplog):
    source = _with_sheet(
        workbook,
        tmp_path / "extra.xlsx",
        "Hierarchy",
        lambda frame: frame.assign(contact_email="private@example.invalid"),
    )
    with caplog.at_level(logging.WARNING, logger="pwc_kpi_forecasting"):
        outputs = ingest_workbook(source, tmp_path / "data", restricted_root=tmp_path / "evaluator")
    assert "contact_email" not in pd.read_parquet(outputs["hierarchy"])
    dropped = [r for r in caplog.records if getattr(r, "issue_code", "") == "unpublished_columns"]
    assert [record.issue_count for record in dropped] == [1]

    source = _with_sheet(
        workbook,
        tmp_path / "observation.xlsx",
        "Train",
        lambda frame: frame.assign(holdout_actual=1),
    )
    with pytest.raises(DataValidationError):
        ingest_workbook(source, tmp_path / "data2", restricted_root=tmp_path / "evaluator2")
    assert not (tmp_path / "data2").exists() and not (tmp_path / "evaluator2").exists()


@pytest.mark.parametrize("failure", [3, 7])
def test_failed_publication_leaves_nothing_and_can_be_retried(
    workbook, tmp_path, monkeypatch, failure
):
    write = pd.DataFrame.to_parquet
    calls = []

    def fail_once(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == failure:
            raise OSError("disk full")
        return write(self, *args, **kwargs)

    data, evaluator = tmp_path / "data", tmp_path / "evaluator"
    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail_once)
    with pytest.raises(OSError, match="disk full"):
        ingest_workbook(workbook, data, restricted_root=evaluator)
    assert not list(data.iterdir())
    assert not evaluator.exists() or not list(evaluator.iterdir())

    outputs = ingest_workbook(workbook, data, restricted_root=evaluator)
    assert all(path.exists() for path in outputs.values())
    assert [path.name for path in data.iterdir()] == ["processed"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_holdout_is_owner_only_and_shared_roots_are_refused(workbook, tmp_path):
    outputs = ingest_workbook(workbook, tmp_path / "data", restricted_root=tmp_path / "evaluator")
    truth = outputs["holdout_truth"]
    assert stat.S_IMODE(truth.stat().st_mode) == 0o600
    assert stat.S_IMODE(truth.parent.stat().st_mode) == 0o700

    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    with pytest.raises(PermissionError, match="0700"):
        ingest_workbook(workbook, tmp_path / "data2", restricted_root=shared)
    assert not (tmp_path / "data2").exists()

    shared.chmod(0o700)
    (shared / truth.name).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(FileExistsError):
        ingest_workbook(workbook, tmp_path / "data2", restricted_root=shared)
