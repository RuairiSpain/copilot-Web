"""Bottom-up, top-down allocation, and weighted KPI aggregation."""

import numpy as np
import pandas as pd

from pwc_kpi_forecasting.schema import ADDITIVE_KPIS


def _validate_tree(hierarchy: pd.DataFrame) -> dict:
    if hierarchy["node_id"].isna().any() or hierarchy["node_id"].duplicated().any():
        raise ValueError("Hierarchy node IDs must be present and unique")
    parents = hierarchy.set_index("node_id")["parent_node_id"].to_dict()
    for node in parents:
        seen = set()
        current = node
        while current in parents:
            if current in seen:
                raise ValueError("Hierarchy contains a cycle")
            seen.add(current)
            parent = parents[current]
            if pd.isna(parent) or parent == "":
                break
            if parent not in parents:
                raise ValueError("Hierarchy contains an unknown parent")
            current = parent
    return parents


def bottom_up_additive(
    forecasts: pd.DataFrame,
    hierarchy: pd.DataFrame,
    value_column: str = "forecast",
) -> pd.DataFrame:
    """Aggregate leaf forecasts to every ancestor, preserving the original leaf rows.

    Every key group (for example KPI, month and origin) must contain each leaf exactly
    once, so pass the hierarchy that was effective for the forecast. Supplied parent
    rows are ignored because parents are always recalculated.
    """
    required = {"node_id", "parent_node_id"}
    if not required.issubset(hierarchy.columns):
        raise ValueError(f"Hierarchy must include {', '.join(sorted(required))}")
    if "kpi" in forecasts and not forecasts["kpi"].isin(ADDITIVE_KPIS).all():
        raise ValueError("Bottom-up summation accepts additive KPIs only")
    parent_map = _validate_tree(hierarchy)
    if not forecasts["node_id"].isin(parent_map).all():
        raise ValueError("Forecast contains an unknown node")
    leaves = set(parent_map) - set(parent_map.values())
    current = forecasts[forecasts["node_id"].isin(leaves)].copy()
    keys = [column for column in forecasts.columns if column not in {"node_id", value_column}]
    current[value_column] = pd.to_numeric(current[value_column], errors="coerce")
    if not np.isfinite(current[value_column].to_numpy(dtype=float)).all():
        raise ValueError("Leaf forecasts must be finite")
    if current.duplicated(["node_id", *keys]).any():
        raise ValueError("Leaf forecasts contain duplicate keys")
    if keys:
        coverage = current.groupby(keys, dropna=False).size()
        complete = coverage.eq(len(leaves)).all() and len(coverage) == len(
            forecasts[keys].drop_duplicates()
        )
    else:
        complete = len(current) == len(leaves)
    if current.empty or not complete:
        raise ValueError("Every hierarchy leaf needs a forecast for each key group")

    ancestry = []
    for leaf in leaves:
        parent = parent_map[leaf]
        while not (pd.isna(parent) or parent == ""):
            ancestry.append((leaf, parent))
            parent = parent_map[parent]
    pairs = pd.DataFrame(ancestry, columns=["node_id", "_ancestor"])
    rolled = (
        current.merge(pairs, on="node_id")
        .groupby(["_ancestor", *keys], dropna=False)[value_column]
        .sum()
        .reset_index()
        .rename(columns={"_ancestor": "node_id"})
    )
    return pd.concat([current, rolled[current.columns]], ignore_index=True)


def top_down_allocate(
    parent_forecasts: pd.DataFrame,
    allocation_shares: pd.DataFrame,
    share_column: str = "share",
    value_column: str = "forecast",
) -> pd.DataFrame:
    """Allocate each parent forecast to children using validated, non-negative shares."""
    if (
        not np.isfinite(allocation_shares[share_column]).all()
        or (allocation_shares[share_column] < 0).any()
    ):
        raise ValueError("Allocation shares must be finite and nonnegative")
    if allocation_shares.duplicated(["parent_node_id", "node_id"]).any():
        raise ValueError("Allocation shares contain duplicate parent/child keys")
    if not parent_forecasts["parent_node_id"].isin(allocation_shares["parent_node_id"]).all():
        raise ValueError("Allocation shares are missing for a forecast parent")
    totals = allocation_shares.groupby("parent_node_id")[share_column].sum()
    if not np.allclose(totals.to_numpy(), 1.0, atol=1e-8):
        raise ValueError("Allocation shares must sum to one for each parent")
    allocated = parent_forecasts.merge(
        allocation_shares, on="parent_node_id", validate="many_to_many"
    )
    allocated[value_column] = allocated[value_column] * allocated[share_column]
    return allocated.drop(columns=[share_column])


def weighted_utilisation(
    chargeable_hours: pd.Series,
    utilisation: pd.Series,
    *,
    available_hours: pd.Series | None = None,
) -> float:
    """Compute utilisation from hours; zero-utilisation positive hours are undefined."""
    hours = pd.to_numeric(chargeable_hours, errors="coerce")
    rates = pd.to_numeric(utilisation, errors="coerce")
    if not hours.index.equals(rates.index):
        raise ValueError("Hours and utilisation must use identical keys")
    if hours.empty or not np.isfinite(hours).all() or not np.isfinite(rates).all():
        raise ValueError("Weighted utilisation requires complete finite observations")
    if hours.lt(0).any() or not rates.between(0, 1).all():
        raise ValueError("Hours must be nonnegative and utilisation within [0,1]")
    if available_hours is not None:
        available = pd.to_numeric(available_hours, errors="coerce")
        if (
            not available.index.equals(hours.index)
            or not np.isfinite(available).all()
            or available.lt(0).any()
            or (hours > available).any()
        ):
            raise ValueError(
                "Available hours must be complete, aligned and at least chargeable hours"
            )
        denominator = available.sum()
        return float(hours.sum() / denominator) if denominator > 0 else float("nan")
    valid = hours.notna() & rates.notna()
    invalid = valid & (rates.eq(0) & hours.gt(0))
    if invalid.any():
        raise ValueError(
            "Cannot infer available hours for positive chargeable hours at zero utilisation"
        )
    if rates.eq(0).any() and rates.gt(0).any():
        raise ValueError(
            "Zero/zero utilisation needs explicit available hours for complete weighting"
        )
    available = pd.Series(np.nan, index=hours.index, dtype=float)
    usable = valid & rates.gt(0)
    available.loc[usable] = hours.loc[usable] / rates.loc[usable]
    denominator = available.sum(min_count=1)
    if pd.isna(denominator) or denominator == 0:
        return float("nan")
    return float(hours.loc[usable].sum() / denominator)


def weighted_debtor_days(debtor_days: pd.Series, revenue: pd.Series) -> float:
    """Compute revenue-weighted debtor days; no-revenue groups have no defined value."""
    days = pd.to_numeric(debtor_days, errors="coerce")
    weights = pd.to_numeric(revenue, errors="coerce")
    if not days.index.equals(weights.index):
        raise ValueError("Days and revenue must use identical keys")
    if days.empty or not np.isfinite(days).all() or not np.isfinite(weights).all():
        raise ValueError("Weighted debtor days requires complete finite observations")
    if weights.lt(0).any():
        raise ValueError("Negative revenue requires an approved explicit weighting policy")
    valid = days.notna() & weights.notna() & weights.ge(0)
    denominator = weights.loc[valid].sum()
    if denominator <= 0:
        return float("nan")
    return float((days.loc[valid] * weights.loc[valid]).sum() / denominator)
