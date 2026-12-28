"""Deterministic fallback forecasters used until KPI AutoML jobs are configured."""

import pandas as pd


def seasonal_naive(
    history: pd.DataFrame,
    forecast_dates: pd.DatetimeIndex,
    value_column: str = "actual_value",
    season_length: int = 12,
) -> pd.Series:
    if season_length < 1:
        raise ValueError("Season length must be positive")
    dates = pd.to_datetime(history["month_start"])
    if dates.isna().any() or dates.dt.day.ne(1).any():
        raise ValueError("History must contain valid month-start dates")
    if dates.duplicated().any():
        raise ValueError("Seasonal naive accepts one observation per month for one series")
    values = pd.Series(history[value_column].to_numpy(), index=dates).sort_index()
    if values.notna().sum() < season_length:
        raise ValueError(f"Seasonal naive requires at least {season_length} observations")
    if forecast_dates.has_duplicates or forecast_dates.hasnans or (forecast_dates.day != 1).any():
        raise ValueError("Forecast dates must be unique month-start dates")
    last_observation = values.index.max()
    if (forecast_dates <= last_observation).any():
        raise ValueError("Forecast dates must follow the historical observations")
    predictions = []
    for date in forecast_dates:
        source = date - pd.DateOffset(months=season_length)
        while source > last_observation:
            source -= pd.DateOffset(months=season_length)
        if source not in values.index or pd.isna(values.loc[source]):
            raise ValueError(f"No seasonal observation for {date.date()}; use an explicit fallback")
        predictions.append(values.loc[source])
    return pd.Series(predictions, index=forecast_dates, dtype=float)


def budget_baseline(
    future: pd.DataFrame,
    value_column: str = "budget_value",
) -> pd.Series:
    if value_column not in future:
        raise ValueError(f"Budget baseline requires {value_column}")
    if future[value_column].isna().any():
        raise ValueError("Budget baseline contains missing monthly budgets")
    return future[value_column].astype(float)
