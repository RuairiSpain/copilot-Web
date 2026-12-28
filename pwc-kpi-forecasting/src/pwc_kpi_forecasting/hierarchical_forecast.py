"""Reconcile a complete set of customer forecasts using explicit KPI weights."""

import logging
from typing import Literal

import numpy as np
import pandas as pd

from pwc_kpi_forecasting.schema import ALL_KPIS
from pwc_kpi_forecasting.validation import raise_on_errors, validate_hierarchy

LOGGER = logging.getLogger(__name__)
KEYS = ["node_id", "month_start", "forecast_origin"]
SUM_COLUMNS = [
    "Revenue",
    "GrossMargin",
    "ChargeableHours",
    "Billings",
    "_available",
    "_debt",
    "_weight",
]


def reconcile_customer_forecasts(
    forecasts: pd.DataFrame,
    available_hours: pd.DataFrame,
    hierarchy: pd.DataFrame,
    *,
    tolerance: float = 1e-8,
    utilisation_policy: Literal["strict", "derive"] = "strict",
    negative_revenue_policy: Literal["reject", "zero_weight"] = "reject",
    undefined_debtor_days_policy: Literal["reject", "null"] = "reject",
) -> pd.DataFrame:
    """Produce all hierarchy levels from complete, consistent L4 forecasts.

    The caller must pass the effective eligible hierarchy for this origin.
    Explicit available-hours forecasts are required even when utilisation is zero.
    Defaults reject anything ambiguous. The alternatives need business approval:

    - ``utilisation_policy="derive"`` replaces supplied customer Utilisation with
      hours / available hours, because independent models rarely agree exactly.
    - ``negative_revenue_policy="zero_weight"`` keeps negative Revenue in totals but
      gives it no DebtorDays weight.
    - ``undefined_debtor_days_policy="null"`` returns a missing parent DebtorDays
      when no child has positive Revenue, instead of failing the whole run.
    """
    if not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Reconciliation tolerance must be finite and nonnegative")
    if (
        utilisation_policy not in {"strict", "derive"}
        or negative_revenue_policy not in {"reject", "zero_weight"}
        or undefined_debtor_days_policy not in {"reject", "null"}
    ):
        raise ValueError("Unknown reconciliation policy")
    hierarchy_columns = {"node_id", "parent_node_id", "level"}
    forecast_columns = {*KEYS, "kpi", "forecast"}
    available_columns = {*KEYS, "available_hours"}
    for data, required, label in (
        (hierarchy, hierarchy_columns, "hierarchy"),
        (forecasts, forecast_columns, "forecasts"),
        (available_hours, available_columns, "available hours"),
    ):
        missing = required - set(data.columns)
        if missing:
            raise ValueError(f"{label} missing columns: {', '.join(sorted(missing))}")
    raise_on_errors(validate_hierarchy(hierarchy))
    if hierarchy["node_id"].isna().any() or hierarchy["node_id"].eq("").any():
        raise ValueError("Hierarchy node IDs must be present")
    if hierarchy["level"].eq("L1").sum() != 1:
        raise ValueError("Hierarchy must have exactly one firm")
    parents = set(hierarchy["parent_node_id"].dropna()) - {""}
    leaves = set(hierarchy.loc[hierarchy["level"].eq("L4"), "node_id"])
    if not leaves or leaves & parents:
        raise ValueError("Hierarchy must contain customer leaves")
    if set(hierarchy.loc[~hierarchy["level"].eq("L4"), "node_id"]) - parents:
        raise ValueError("All non-customer nodes must have eligible children")
    if forecasts.empty or set(forecasts["node_id"]) != leaves:
        raise ValueError("Forecasts must cover exactly the eligible customers")
    if not forecasts["kpi"].isin(ALL_KPIS).all():
        raise ValueError("Forecast contains an unsupported KPI")
    if forecasts.duplicated([*KEYS, "kpi"]).any():
        raise ValueError("Forecast contains duplicate customer/KPI/month/origin keys")
    if available_hours.duplicated(KEYS).any():
        raise ValueError("Available-hours forecasts contain duplicate keys")
    if forecasts[[*KEYS, "kpi"]].isna().any().any() or available_hours[KEYS].isna().any().any():
        raise ValueError("Forecast keys must not be missing")
    numeric = pd.to_numeric(forecasts["forecast"], errors="coerce")
    availability = pd.to_numeric(available_hours["available_hours"], errors="coerce")
    if not np.isfinite(numeric.to_numpy(dtype=float)).all():
        raise ValueError("Forecast values must be finite")
    if not np.isfinite(availability.to_numpy(dtype=float)).all():
        raise ValueError("Available-hours values must be finite")
    if forecasts["month_start"].map(lambda value: pd.Timestamp(value).day != 1).any():
        raise ValueError("Forecast months must start on the first day of a month")
    origins = pd.to_datetime(forecasts["forecast_origin"], errors="raise")
    if getattr(origins.dt, "tz", None) is None:
        raise ValueError("Forecast origins must be timezone aware")

    data = forecasts.copy()
    data["forecast"] = numeric
    wide = data.pivot(index=KEYS, columns="kpi", values="forecast")
    if set(wide.columns) != ALL_KPIS or wide.isna().any().any():
        raise ValueError("Every customer/month/origin requires all six KPI forecasts")
    groups = wide.reset_index()[["month_start", "forecast_origin"]].drop_duplicates()
    if len(wide) != len(leaves) * len(groups):
        raise ValueError("Customer forecast coverage differs across months or origins")
    weights = available_hours.copy()
    weights["available_hours"] = availability
    if len(weights) != len(wide):
        raise ValueError("Available-hours coverage must match customer forecast coverage")
    joined = wide.reset_index().merge(
        weights[KEYS + ["available_hours"]], on=KEYS, how="left", validate="one_to_one"
    )
    if joined["available_hours"].isna().any():
        raise ValueError("Missing available-hours forecast")
    if (
        joined["available_hours"].le(0).any()
        or joined["ChargeableHours"].lt(0).any()
        or joined["ChargeableHours"].gt(joined["available_hours"]).any()
    ):
        raise ValueError("Invalid available hours or chargeable hours")
    rate = joined["ChargeableHours"] / joined["available_hours"]
    mismatched = ~np.isclose(joined["Utilisation"], rate, atol=tolerance, rtol=0)
    if utilisation_policy == "strict":
        if not joined["Utilisation"].between(0, 1).all():
            raise ValueError("Customer utilisation must be within [0,1]")
        if mismatched.any():
            raise ValueError("Customer utilisation does not match hours / available hours")
    else:
        _log_policy("utilisation_derived", int(mismatched.sum()))
    negative = joined["Revenue"].lt(0)
    if negative.any():
        if negative_revenue_policy == "reject":
            raise ValueError("Negative revenue requires an approved weighting policy")
        _log_policy("negative_revenue_zero_weight", int(negative.sum()))
    joined["_available"] = joined["available_hours"]
    joined["_weight"] = joined["Revenue"].clip(lower=0)
    joined["_debt"] = joined["DebtorDays"] * joined["_weight"]
    current = joined[KEYS + SUM_COLUMNS + ["DebtorDays"]]
    parent_map = hierarchy.set_index("node_id")["parent_node_id"]
    levels = hierarchy.set_index("node_id")["level"]
    results = []
    for depth in ("L4", "L3", "L2", "L1"):
        if not current["node_id"].map(levels).eq(depth).all():
            raise ValueError("Forecast traversal does not match hierarchy levels")
        current = current.copy()
        current["Utilisation"] = current["ChargeableHours"] / current["_available"]
        if depth != "L4":
            undefined = current["_weight"].eq(0)
            if undefined.any():
                if undefined_debtor_days_policy == "reject":
                    raise ValueError("DebtorDays is undefined when total forecast revenue is zero")
                _log_policy("debtor_days_undefined", int(undefined.sum()))
            current["DebtorDays"] = current["_debt"] / current["_weight"].where(~undefined)
        results.append(
            current.melt(
                id_vars=KEYS,
                value_vars=sorted(ALL_KPIS),
                var_name="kpi",
                value_name="forecast",
            )
        )
        # Retain positive-revenue weight and debt components.  Parent Revenue remains
        # additive/net, while these hidden components preserve the intended DebtorDays
        # weighted average instead of recomputing it from net Revenue.
        positive = current[KEYS].assign(kpi="PositiveRevenueWeight", forecast=current["_weight"])
        debt = current[KEYS].assign(kpi="DebtorNumerator", forecast=current["_debt"])
        results.append(pd.concat([positive, debt], ignore_index=True))
        if depth == "L1":
            break
        current["node_id"] = current["node_id"].map(parent_map)
        current = current.groupby(KEYS, as_index=False, dropna=False)[SUM_COLUMNS].sum()
    result = pd.concat(results, ignore_index=True)
    result["level"] = result["node_id"].map(levels)
    return result.sort_values(
        ["forecast_origin", "month_start", "level", "node_id", "kpi"]
    ).reset_index(drop=True)


def _log_policy(code: str, count: int) -> None:
    if count:
        LOGGER.warning(
            "Reconciliation policy applied",
            extra={
                "event_code": "reconciliation_policy_applied",
                "issue_code": code,
                "issue_count": count,
            },
        )
