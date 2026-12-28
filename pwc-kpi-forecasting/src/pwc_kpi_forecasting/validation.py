"""Input, hierarchy, leakage, and reconciliation checks."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pwc_kpi_forecasting.schema import (
    ADDITIVE_KPIS,
    ALL_KPIS,
    REQUIRED_HIERARCHY_COLUMNS,
    REQUIRED_OBSERVATION_COLUMNS,
)

NUMERIC_COLUMNS = ("actual_value", "budget_value", "budget_fy_total")
DEFAULT_ROUNDING_UNIT = 0.01
# Absorbs binary floating-point noise only; it is not a business tolerance.
FLOAT_NOISE = 1e-9


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    severity: str = "error"
    count: int = 1


class DataValidationError(ValueError):
    """Carries issue codes and counts that are safe to log; the message may name nodes."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        super().__init__("; ".join(f"{issue.code}: {issue.message}" for issue in issues))


def is_safe_identifier(value: object) -> bool:
    return bool(pd.notna(value)) and str(value).strip() != "" and str(value).isprintable()


def _counted(code: str, count: int, message: str, severity: str = "error") -> list[ValidationIssue]:
    return [ValidationIssue(code, f"{count} {message}", severity, count)] if count else []


def validate_observations(frame: pd.DataFrame) -> list[ValidationIssue]:
    columns = set(frame.columns)
    missing = REQUIRED_OBSERVATION_COLUMNS - columns
    if missing:
        return [
            ValidationIssue(
                "missing_columns", f"Missing columns: {', '.join(sorted(missing))}", "error"
            )
        ]
    # An extra or duplicated column could carry future actuals into the training root.
    issues = _counted(
        "unexpected_columns",
        len(columns - REQUIRED_OBSERVATION_COLUMNS),
        "columns are outside the observation contract",
    )

    identifiers = frame[["node_id", "kpi", "series_id"]]
    blank = identifiers.isna() | identifiers.astype(str).apply(lambda c: c.str.strip().eq(""))
    issues += _counted(
        "missing_identifiers", int(blank.any(axis=1).sum()), "rows lack a node, KPI or series ID"
    )
    issues += _counted(
        "unknown_kpi", int((~frame["kpi"].isin(ALL_KPIS)).sum()), "rows have an unsupported KPI"
    )

    date_values = pd.to_datetime(frame["month_start"], errors="coerce")
    invalid_dates = date_values.isna() | (date_values.dt.day != 1)
    issues += _counted(
        "invalid_month_start", int(invalid_dates.sum()), "invalid month_start values"
    )

    numeric = {}
    for column in NUMERIC_COLUMNS:
        numeric[column] = pd.to_numeric(frame[column], errors="coerce")
        invalid = (frame[column].notna() & numeric[column].isna()) | np.isinf(numeric[column])
        issues += _counted(
            "invalid_numeric_value",
            int(invalid.sum()),
            f"{column} values are nonnumeric or infinite",
        )

    valid = date_values.notna()
    months = date_values.dt.month
    expected_fiscal_month = (months - 6) % 12 + 1
    # Accept both 2027 and FY2027 labels.
    fiscal_year = pd.to_numeric(
        frame["fiscal_year"].astype(str).str.strip().str.replace(r"^FY\s*", "", regex=True),
        errors="coerce",
    )
    inconsistent = valid & (
        pd.to_numeric(frame["calendar_month"], errors="coerce").ne(months)
        | pd.to_numeric(frame["fiscal_month"], errors="coerce").ne(expected_fiscal_month)
        | pd.to_numeric(frame["months_to_fy_end"], errors="coerce").ne(12 - expected_fiscal_month)
        | fiscal_year.ne(date_values.dt.year + months.ge(6))
    )
    issues += _counted(
        "inconsistent_fiscal_calendar",
        int(inconsistent.sum()),
        "rows have inconsistent calendar or fiscal values",
    )

    issues += _counted(
        "missing_actual_values",
        int(frame["actual_value"].isna().sum()),
        "rows have missing actual_value; they are not treated as zeros",
        "warning",
    )
    issues += _counted(
        "duplicate_observations",
        int(frame.duplicated(["node_id", "kpi", "month_start"], keep=False).sum()),
        "duplicate node/KPI/month rows",
    )
    actual = numeric["actual_value"]
    issues += _counted(
        "invalid_utilisation",
        int((frame["kpi"].eq("Utilisation") & actual.notna() & ~actual.between(0, 1)).sum()),
        "Utilisation values outside [0, 1]",
    )

    month_index = (date_values.dt.year * 12 + months)[valid]
    spans = month_index.groupby([frame.loc[valid, "node_id"], frame.loc[valid, "kpi"]]).agg(
        ["nunique", "min", "max"]
    )
    issues += _counted(
        "short_history",
        int(spans["nunique"].lt(12).sum()),
        "series have fewer than 12 observed months",
        "warning",
    )
    issues += _counted(
        "monthly_gaps",
        int((spans["max"] - spans["min"] + 1).gt(spans["nunique"]).sum()),
        "series have missing months within their observed span",
        "warning",
    )
    return issues


def validate_observation_hierarchy(
    observations: pd.DataFrame,
    hierarchy: pd.DataFrame,
) -> list[ValidationIssue]:
    """Ensure every observation's node, level, and parent agree with the hierarchy asset."""
    lookup = hierarchy.set_index("node_id")[["parent_node_id", "level"]]
    unknown = ~observations["node_id"].isin(lookup.index)
    if unknown.any():
        return _counted(
            "unknown_observation_nodes",
            int(unknown.sum()),
            "observation rows reference nodes absent from the hierarchy",
        )
    expected_parent = observations["node_id"].map(lookup["parent_node_id"])
    expected_level = observations["node_id"].map(lookup["level"])
    actual_parent = observations["parent_node_id"].fillna("")
    expected_parent = expected_parent.fillna("")
    bad_parent = actual_parent.astype(str).ne(expected_parent.astype(str))
    bad_level = observations["level"].astype(str).ne(expected_level.astype(str))
    return _counted(
        "observation_parent_mismatch",
        int(bad_parent.sum()),
        "rows have parent_node_id inconsistent with hierarchy",
    ) + _counted(
        "observation_level_mismatch",
        int(bad_level.sum()),
        "rows have level inconsistent with hierarchy",
    )


def validate_hierarchy(hierarchy: pd.DataFrame) -> list[ValidationIssue]:
    missing = REQUIRED_HIERARCHY_COLUMNS - set(hierarchy.columns)
    if missing:
        return [
            ValidationIssue(
                "missing_hierarchy_columns", f"Missing columns: {', '.join(sorted(missing))}"
            )
        ]

    issues: list[ValidationIssue] = []
    if hierarchy["node_id"].duplicated().any():
        issues.append(ValidationIssue("duplicate_nodes", "Hierarchy node_id values must be unique"))
    # Node IDs reach email text and logs; control and bidi characters could spoof content.
    unsafe = ~hierarchy["node_id"].map(is_safe_identifier).astype(bool)
    issues += _counted(
        "invalid_node_id", int(unsafe.sum()), "node_id values are blank or not printable"
    )
    nodes = set(hierarchy["node_id"].dropna())
    levels = hierarchy.set_index("node_id")["level"].to_dict()
    parents = hierarchy.set_index("node_id")["parent_node_id"].to_dict()
    for node, parent in parents.items():
        if levels[node] not in {"L1", "L2", "L3", "L4"}:
            issues.append(
                ValidationIssue(
                    "invalid_level", f"Node {node} has unsupported level {levels[node]}"
                )
            )
            continue
        if pd.isna(parent) or parent == "":
            if levels[node] != "L1":
                issues.append(ValidationIssue("orphan_node", f"Non-root node {node} has no parent"))
            continue
        if parent not in nodes:
            issues.append(
                ValidationIssue("missing_parent", f"Node {node} references missing parent {parent}")
            )
        elif levels.get(parent) != f"L{int(levels[node][1:]) - 1}":
            issues.append(
                ValidationIssue(
                    "invalid_parent_level", f"Parent {parent} is not one level above {node}"
                )
            )

    for node in nodes:
        seen: set[str] = set()
        current = node
        while current in parents and pd.notna(parents[current]) and parents[current] != "":
            if current in seen:
                issues.append(
                    ValidationIssue("hierarchy_cycle", f"Cycle detected from node {node}")
                )
                break
            seen.add(current)
            current = parents[current]
    return issues


def validate_training_cutoff(frame: pd.DataFrame, maximum_observation: str = "2024-05-01") -> None:
    """Reject training rows after FY2024, preserving validation/test/holdout boundaries."""
    dates = pd.to_datetime(frame["month_start"], errors="coerce")
    future = dates > pd.Timestamp(maximum_observation)
    if future.any():
        latest = dates[future].max().date()
        raise ValueError(
            f"Training partition contains observations after {maximum_observation}: {latest}"
        )


def _parents(hierarchy: pd.DataFrame) -> pd.Series:
    linked = hierarchy["parent_node_id"].notna() & hierarchy["parent_node_id"].ne("")
    return hierarchy[linked].set_index("node_id")["parent_node_id"]


def _unit(rounding: float | Mapping[str, float], kpi: str) -> float:
    unit = rounding.get(kpi, DEFAULT_ROUNDING_UNIT) if isinstance(rounding, Mapping) else rounding
    if not np.isfinite(unit) or unit < 0:
        raise ValueError("Rounding units must be finite and nonnegative")
    return unit


def validate_additive_reconciliation(
    observations: pd.DataFrame,
    hierarchy: pd.DataFrame,
    rounding: float | Mapping[str, float] = DEFAULT_ROUNDING_UNIT,
) -> list[ValidationIssue]:
    """Compare additive parents with their direct children, including missing coverage.

    `rounding` is the unit each source value was rounded to. A parent and its n
    children can each be half a unit out, so the permitted difference is
    (n + 1) / 2 units. Months blank for a parent and all its children are skipped.
    """
    parent_map = _parents(hierarchy)
    additive = observations.loc[
        observations["kpi"].isin(ADDITIVE_KPIS), ["node_id", "kpi", "month_start", "actual_value"]
    ].dropna(subset=["actual_value"])
    additive = additive.assign(actual_value=pd.to_numeric(additive["actual_value"]))
    keys = ["parent", "kpi", "month_start"]
    children = (
        additive.assign(parent=additive["node_id"].map(parent_map))
        .dropna(subset=["parent"])
        .groupby(keys)["actual_value"]
        .agg(child_sum="sum", child_count="size")
    )
    parents = (
        additive[additive["node_id"].isin(set(parent_map))]
        .rename(columns={"node_id": "parent", "actual_value": "parent_value"})
        .groupby(keys)["parent_value"]
        .first()
    )
    compared = children.join(parents, how="outer").reset_index()
    no_parent = compared["parent_value"].isna()
    # A parent whose customers have all left may legitimately report zero.
    no_children = compared["child_count"].isna() & compared["parent_value"].ne(0)
    units = compared["kpi"].map(lambda kpi: _unit(rounding, kpi)).astype(float)
    allowed = units * (compared["child_count"] + 1) / 2
    noise = compared["parent_value"].abs() * FLOAT_NOISE + FLOAT_NOISE
    differs = (compared["parent_value"] - compared["child_sum"]).abs() > allowed + noise
    return (
        _counted(
            "additive_parent_missing",
            int(no_parent.sum()),
            "parent/KPI/month values are missing although children have values",
        )
        + _counted(
            "additive_children_missing",
            int(no_children.sum()),
            "nonzero parent/KPI/month values have no child values",
        )
        + _counted(
            "additive_reconciliation",
            int(differs.sum()),
            "additive parent/month values differ from child sums by more than source rounding",
        )
    )


def validate_weighted_reconciliation(
    observations: pd.DataFrame,
    hierarchy: pd.DataFrame,
    rounding: float | Mapping[str, float] = DEFAULT_ROUNDING_UNIT,
) -> list[ValidationIssue]:
    """Verify parent Utilisation and DebtorDays against direct-child values and weights.

    Permitted differences propagate the rounding of each input through the ratio.
    Customers with no hours and no utilisation have unknown available hours, so
    their parents are checked only against the upper bound and reported.
    """
    kpis = ["ChargeableHours", "DebtorDays", "Revenue", "Utilisation"]
    parent_map = _parents(hierarchy)
    source = observations.loc[
        observations["kpi"].isin(kpis), ["node_id", "month_start", "kpi", "actual_value"]
    ].dropna(subset=["actual_value"])
    source = source.assign(actual_value=pd.to_numeric(source["actual_value"]))
    wide = (
        source.groupby(["node_id", "month_start", "kpi"])["actual_value"]
        .first()
        .unstack("kpi")
        .reindex(columns=kpis)
        .reset_index()
    )
    half = {kpi: _unit(rounding, kpi) / 2 for kpi in kpis}
    keys = ["parent", "month_start"]
    children = wide.assign(parent=wide["node_id"].map(parent_map)).dropna(subset=["parent"])
    parents = (
        wide[wide["node_id"].isin(set(parent_map))]
        .rename(columns={"node_id": "parent"})
        .set_index(keys)
        .add_prefix("parent_")
    )

    hours, rate = children["ChargeableHours"], children["Utilisation"]
    active = rate.gt(0) & hours.ge(0)
    days, revenue = children["DebtorDays"], children["Revenue"]
    # Undefined debtor days are legitimate only when there is no revenue to weight.
    weighted_days = days.where(~(days.isna() & revenue.eq(0)), 0.0)
    children = children.assign(
        hours=hours.where(active, 0.0),
        available=(hours / rate).where(active, 0.0),
        available_error=(
            (half["ChargeableHours"] + hours * half["Utilisation"] / rate)
            / np.maximum(rate - half["Utilisation"], rate / 2)
        ).where(active, 0.0),
        idle=hours.eq(0) & (rate.eq(0) | rate.isna()),
        bad_hours=(hours.isna() != rate.isna()) & ~(hours.eq(0) & rate.isna())
        | (rate.eq(0) & hours.gt(0))
        | hours.lt(0),
        debt=weighted_days * revenue,
        absolute_days=weighted_days.abs(),
        negative_revenue=revenue.lt(0),
        bad_days=weighted_days.isna() != revenue.isna(),
        has_hours=hours.notna() | rate.notna(),
        has_days=days.notna() | revenue.notna(),
    )
    totals = children.groupby(keys)[
        [
            "hours",
            "available",
            "available_error",
            "idle",
            "bad_hours",
            "debt",
            "Revenue",
            "absolute_days",
            "negative_revenue",
            "bad_days",
            "has_hours",
            "has_days",
        ]
    ].sum()
    checked = totals.join(parents, how="outer")
    counts = ["idle", "bad_hours", "negative_revenue", "bad_days", "has_hours", "has_days"]
    checked[counts] = checked[counts].fillna(0)

    actual = checked["parent_Utilisation"]
    usable = checked["bad_hours"].eq(0) & checked["available"].gt(0)
    available = checked["available"].where(usable)
    expected = checked["hours"] / available
    allowed = (
        half["Utilisation"]
        + (checked["has_hours"] * half["ChargeableHours"] + expected * checked["available_error"])
        / available
        + FLOAT_NOISE
    )
    unverifiable = usable & checked["idle"].gt(0)
    utilisation_differs = (actual - expected).gt(allowed) | (
        ~unverifiable & (expected - actual).gt(allowed)
    )

    actual_days = checked["parent_DebtorDays"]
    days_usable = (
        checked["bad_days"].eq(0) & checked["negative_revenue"].eq(0) & checked["Revenue"].gt(0)
    )
    weight = checked["Revenue"].where(days_usable)
    expected_days = checked["debt"] / weight
    days_allowed = (
        2 * half["DebtorDays"]
        + half["Revenue"]
        * (checked["absolute_days"] + checked["has_days"] * expected_days.abs())
        / weight
        + FLOAT_NOISE
    )
    return (
        _counted(
            "invalid_utilisation_weights",
            int(checked["bad_hours"].gt(0).sum()),
            "parent/months have incomplete or contradictory child hours and Utilisation",
        )
        + _counted(
            "invalid_debtor_days_weights",
            int(checked["bad_days"].gt(0).sum()),
            "parent/months have incomplete child DebtorDays and Revenue",
        )
        + _counted(
            "negative_revenue_weights",
            int(checked["negative_revenue"].gt(0).sum()),
            "parent/months have negative child revenue and need an approved weighting policy",
        )
        + _counted(
            "weighted_children_missing",
            int((actual.fillna(0).ne(0) & checked["has_hours"].eq(0)).sum())
            + int((actual_days.fillna(0).ne(0) & checked["has_days"].eq(0)).sum()),
            "weighted parent/month values have no child values",
        )
        + _counted(
            "weighted_parent_missing",
            int((actual.isna() & usable).sum()) + int((actual_days.isna() & days_usable).sum()),
            "weighted parent/month values are missing although children have values",
        )
        + _counted(
            "weighted_utilisation_unverifiable",
            int(unverifiable.sum()),
            "parent/months include idle customers whose available hours are unknown",
            "warning",
        )
        + _counted(
            "weighted_utilisation_reconciliation",
            int(utilisation_differs.sum()),
            "parent/month Utilisation values differ from weighted child values",
        )
        + _counted(
            "weighted_debtor_days_reconciliation",
            int((actual_days - expected_days).abs().gt(days_allowed).sum()),
            "parent/month DebtorDays values differ from revenue-weighted child values",
        )
    )


def raise_on_errors(issues: Iterable[ValidationIssue]) -> None:
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise DataValidationError(errors)
