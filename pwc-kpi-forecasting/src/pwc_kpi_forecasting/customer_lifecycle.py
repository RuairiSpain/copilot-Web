"""Observed customer history summaries that do not infer future termination dates."""

import pandas as pd


def customer_lifecycle(observations: pd.DataFrame, as_of: str | pd.Timestamp) -> pd.DataFrame:
    """Summarize first/last non-missing observations using data available at the cutoff."""
    required = {"l4_customer", "kpi", "month_start", "actual_value"}
    missing = required - set(observations.columns)
    if missing:
        raise ValueError(f"Lifecycle input is missing columns: {', '.join(sorted(missing))}")
    cutoff = pd.Timestamp(as_of)
    eligible = observations[
        observations["l4_customer"].notna()
        & observations["l4_customer"].ne("")
        & observations["actual_value"].notna()
        & (pd.to_datetime(observations["month_start"]) <= cutoff)
    ]
    result = (
        eligible.groupby(["l4_customer", "kpi"])["month_start"]
        .agg(first_observed="min", last_observed="max", observed_months="nunique")
        .reset_index()
    )
    result["as_of"] = cutoff
    return result
