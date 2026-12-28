"""Turn the Fabric source tables into one validated load and find what changed."""

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID, uuid5

import pandas as pd

from pwc_kpi_forecasting.schema import (
    ALL_KPIS,
    KPI_UNITS,
    PUBLISHED_HIERARCHY_COLUMNS,
    SOURCE_OBSERVATION_COLUMNS,
)
from pwc_kpi_forecasting.validation import (
    DataValidationError,
    ValidationIssue,
    raise_on_errors,
    validate_additive_reconciliation,
    validate_hierarchy,
    validate_observations,
    validate_weighted_reconciliation,
)

KEYS = ["node_id", "kpi", "month_start"]
# A load that loses more series than this is an incomplete extract, not churn.
MINIMUM_SERIES_KEPT = 0.9
EVENT_NAMESPACE = UUID("2f0c3a52-5d0b-4c39-9a55-0d8d2c0f7f11")
OPTIONAL_HIERARCHY_COLUMNS = {
    "l2_line_of_service",
    "l3_profit_centre",
    "l4_customer",
    "customer_sector",
}


def _reject(code: str, message: str, count: int = 1) -> None:
    raise DataValidationError([ValidationIssue(code, message, "error", count)])


def _project(frame: pd.DataFrame, columns: tuple[str, ...], label: str) -> pd.DataFrame:
    missing = [name for name in columns if name not in frame.columns]
    if missing:
        _reject("missing_columns", f"{label} lacks: {', '.join(missing)}", len(missing))
    return frame[list(columns)].copy()


def normalise_hierarchy(source: pd.DataFrame) -> pd.DataFrame:
    absent = OPTIONAL_HIERARCHY_COLUMNS - set(source.columns)
    source = source.assign(**dict.fromkeys(absent))
    hierarchy = _project(source, PUBLISHED_HIERARCHY_COLUMNS, "The hierarchy table")
    raise_on_errors(validate_hierarchy(hierarchy))
    if hierarchy["level"].eq("L1").sum() != 1:
        _reject("root_count", "The hierarchy needs exactly one L1 node")
    return hierarchy.reset_index(drop=True)


def normalise_observations(
    source: pd.DataFrame, hierarchy: pd.DataFrame, columns: Mapping[str, str]
) -> pd.DataFrame:
    """Rename the source columns and derive everything that follows from node and month."""
    source = source.rename(columns={theirs: ours for ours, theirs in columns.items()})
    frame = _project(source, SOURCE_OBSERVATION_COLUMNS, "The observations table")
    months = pd.to_datetime(frame["month_start"], errors="coerce")
    invalid_months = int((months.isna() | months.dt.day.ne(1)).sum())
    if invalid_months:
        _reject("invalid_month_start", "Months must be first days", invalid_months)
    unknown = int((~frame["node_id"].isin(hierarchy["node_id"])).sum())
    if unknown:
        _reject("unknown_observation_nodes", "Rows have nodes outside the hierarchy", unknown)
    frame["month_start"] = months
    for name in ("actual_value", "budget_value", "budget_fy_total"):
        converted = pd.to_numeric(frame[name], errors="coerce")
        nonnumeric = int((converted.isna() & frame[name].notna()).sum())
        if nonnumeric:
            _reject("invalid_numeric_value", f"{name} has text values", nonnumeric)
        frame[name] = converted.astype(float)
    frame = frame.merge(hierarchy, on="node_id", how="left", validate="many_to_one")
    month = months.dt.month.to_numpy()
    fiscal_month = (month - 6) % 12 + 1
    frame = frame.assign(
        fiscal_year=months.dt.year.to_numpy() + (month >= 6),
        fiscal_month=fiscal_month,
        months_to_fy_end=12 - fiscal_month,
        calendar_month=month,
        unit=frame["kpi"].map(KPI_UNITS),
        series_id=frame["node_id"].astype(str) + "|" + frame["kpi"].astype(str),
    )
    raise_on_errors(validate_observations(frame))
    return frame


def closed_month(observations: pd.DataFrame, now: datetime) -> pd.Timestamp:
    """The latest finished month for which the firm has an actual for every KPI."""
    firm = observations[observations["level"].eq("L1") & observations["actual_value"].notna()]
    complete = firm.groupby("month_start")["kpi"].nunique().eq(len(ALL_KPIS))
    current = pd.Timestamp(year=now.year, month=now.month, day=1)
    months = [month for month in complete.index[complete] if month < current]
    if not months:
        _reject("no_closed_month", "No finished month has all six firm actuals")
    return max(months)


def prepare_load(
    source_observations: pd.DataFrame,
    source_hierarchy: pd.DataFrame,
    *,
    columns: Mapping[str, str],
    rounding: Mapping[str, float],
    now: datetime,
    previous: pd.DataFrame | None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    """Validate a load. ``previous`` holds the keys and actuals of the last accepted one.

    Actuals of the open month are removed: they are incomplete and would look like anomalies.
    """
    hierarchy = normalise_hierarchy(source_hierarchy)
    observations = normalise_observations(source_observations, hierarchy, columns)
    closed = closed_month(observations, now)
    observations.loc[observations["month_start"].gt(closed), "actual_value"] = float("nan")
    raise_on_errors(validate_additive_reconciliation(observations, hierarchy, rounding))
    raise_on_errors(validate_weighted_reconciliation(observations, hierarchy, rounding))
    if not observations["month_start"].gt(closed).any():
        _reject("no_future_months", "Budgets after the closed month are missing")
    if previous is not None and not previous.empty:
        known = previous[previous["actual_value"].notna()]
        if closed < known["month_start"].max():
            _reject("closed_month_regressed", "The source is older than the last load")
        before = known[["node_id", "kpi"]].drop_duplicates()
        kept = before.merge(observations[["node_id", "kpi"]].drop_duplicates())
        if len(kept) < MINIMUM_SERIES_KEPT * len(before):
            _reject("series_missing", "Series of the last load are gone", len(before) - len(kept))
    return observations, hierarchy, closed


def actual_events(
    observations: pd.DataFrame,
    previous: pd.DataFrame | None,
    *,
    load_id: str,
    available_at: datetime,
) -> pd.DataFrame:
    """One row for each actual that is new, restated or withdrawn since the last load."""
    current = observations[[*KEYS, "actual_value"]]
    if previous is None or previous.empty:
        previous = current.iloc[0:0]
    previous = previous[[*KEYS, "actual_value"]].rename(columns={"actual_value": "previous_value"})
    merged = current.merge(previous, on=KEYS, how="outer", validate="one_to_one")
    same = merged["actual_value"].eq(merged["previous_value"]) | (
        merged["actual_value"].isna() & merged["previous_value"].isna()
    )
    events = merged[~same].reset_index(drop=True)
    names = zip(
        events["node_id"], events["kpi"], events["month_start"].dt.strftime("%Y-%m"), strict=True
    )
    events["event_id"] = [str(uuid5(EVENT_NAMESPACE, "|".join((load_id, *name)))) for name in names]
    events["load_id"] = load_id
    events["available_at"] = pd.Timestamp(available_at)
    return events
