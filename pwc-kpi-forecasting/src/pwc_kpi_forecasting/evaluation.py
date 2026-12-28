"""Forecast metrics, rolling-origin backtests, and baseline acceptance checks."""

import math
from collections.abc import Callable

import numpy as np
import pandas as pd


def _validate_pair(actual: pd.Series, forecast: pd.Series) -> None:
    if actual.empty or forecast.empty or not actual.index.equals(forecast.index):
        raise ValueError("Metrics require nonempty actual/forecast series with identical keys")
    if actual.index.has_duplicates:
        raise ValueError("Metric observation keys must be unique")
    if (
        not np.isfinite(actual.to_numpy(dtype=float)).all()
        or not np.isfinite(forecast.to_numpy(dtype=float)).all()
    ):
        raise ValueError("Metrics require finite observations and complete forecast coverage")


def wape(actual: pd.Series, forecast: pd.Series) -> float:
    _validate_pair(actual, forecast)
    denominator = actual.abs().sum()
    if denominator == 0:
        return float("nan")
    return float((actual - forecast).abs().sum() / denominator)


def rmse(actual: pd.Series, forecast: pd.Series) -> float:
    _validate_pair(actual, forecast)
    return float(math.sqrt(((actual - forecast) ** 2).mean()))


def bias(actual: pd.Series, forecast: pd.Series) -> float:
    _validate_pair(actual, forecast)
    denominator = actual.abs().sum()
    if denominator == 0:
        return float("nan")
    return float((forecast - actual).sum() / denominator)


def rolling_origin_backtest(
    series: pd.DataFrame,
    predictor: Callable[[pd.DataFrame, pd.DataFrame], pd.Series],
    origins: list[pd.Timestamp],
    horizon: int = 12,
) -> pd.DataFrame:
    """Evaluate every origin using only observations strictly before that origin."""
    if horizon < 1:
        raise ValueError("Backtest horizon must be positive")
    if series["month_start"].duplicated().any():
        raise ValueError("Backtest input must be a single series with unique month keys")
    rows = []
    series = series.sort_values("month_start")
    for origin in origins:
        history = series[series["month_start"] < origin]
        actual = series[
            (series["month_start"] >= origin)
            & (series["month_start"] < origin + pd.DateOffset(months=horizon))
        ]
        if history.empty or actual.empty:
            continue
        future_features = actual.drop(columns=["actual_value"], errors="ignore")
        predictions = predictor(history, future_features)
        if (
            len(predictions) != len(actual)
            or not np.isfinite(predictions.to_numpy(dtype=float)).all()
        ):
            raise ValueError("Predictor returned incomplete or nonfinite forecast coverage")
        rows.append(
            pd.DataFrame(
                {
                    "month_start": actual["month_start"],
                    "actual": actual["actual_value"].to_numpy(),
                    "forecast": predictions.to_numpy(),
                    "origin": origin,
                }
            )
        )
    return (
        pd.concat(rows, ignore_index=True)
        if rows
        else pd.DataFrame(columns=["month_start", "actual", "forecast", "origin"])
    )


def baseline_acceptance(
    candidate_wape: float, budget_wape: float, naive_wape: float, tolerance: float = 0.0
) -> bool:
    if any(
        not math.isfinite(value) or value < 0
        for value in (
            candidate_wape,
            budget_wape,
            naive_wape,
            tolerance,
        )
    ):
        return False
    baseline = min(budget_wape, naive_wape)
    return (
        math.isfinite(candidate_wape)
        and math.isfinite(baseline)
        and candidate_wape < baseline * (1 + tolerance)
    )


def evaluation_record(
    actual: pd.Series,
    forecast: pd.Series,
    *,
    kpi: str,
    level: str,
    model: str,
    window: str,
) -> dict[str, object]:
    return {
        "kpi": kpi,
        "hierarchy_level": level,
        "model": model,
        "evaluation_window": window,
        "wape": wape(actual, forecast),
        "rmse": rmse(actual, forecast),
        "bias": bias(actual, forecast),
    }
