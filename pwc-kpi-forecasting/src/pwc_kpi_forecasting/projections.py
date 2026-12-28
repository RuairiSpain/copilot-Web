"""Financial-year projection calculations."""

import pandas as pd

from pwc_kpi_forecasting.reconciliation import weighted_debtor_days, weighted_utilisation


def project_additive_fy(
    actual_ytd: float,
    remaining_forecast: float,
    annual_budget: float,
) -> dict[str, float]:
    projected = actual_ytd + remaining_forecast
    return {
        "ytd_actual": actual_ytd,
        "remaining_forecast": remaining_forecast,
        "projected_fy_actual": projected,
        "annual_budget": annual_budget,
        "projected_variance": projected - annual_budget,
    }


def project_weighted_fy(
    kpi: str,
    actual_ytd: pd.DataFrame,
    forecast_remaining: pd.DataFrame,
) -> float:
    """Return full-year Utilisation or DebtorDays without summing monthly ratios/days."""
    combined = pd.concat([actual_ytd, forecast_remaining], ignore_index=True)
    if kpi == "Utilisation":
        return weighted_utilisation(combined["chargeable_hours"], combined["utilisation"])
    if kpi == "DebtorDays":
        return weighted_debtor_days(combined["debtor_days"], combined["revenue"])
    raise ValueError(f"{kpi} is not a weighted KPI")
