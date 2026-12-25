"""Stable table schemas for downstream reporting."""

MONTHLY_FORECAST_COLUMNS = [
    "node_id",
    "kpi",
    "month_start",
    "forecast_origin",
    "actual_value",
    "budget_value",
    "forecast_value",
    "variance",
    "model_version",
]

FY_PROJECTION_COLUMNS = [
    "node_id",
    "kpi",
    "fiscal_year",
    "forecast_origin",
    "ytd_actual",
    "remaining_forecast",
    "projected_fy_actual",
    "annual_budget",
    "projected_variance",
    "model_version",
]

MODEL_EVALUATION_COLUMNS = [
    "kpi",
    "hierarchy_level",
    "model",
    "evaluation_window",
    "wape",
    "rmse",
    "bias",
    "baseline_comparison",
    "reconciliation_status",
]


def validate_output_columns(table, required: list[str]) -> None:
    missing = set(required) - set(table.columns)
    if missing:
        raise ValueError(f"Output table is missing columns: {', '.join(sorted(missing))}")
