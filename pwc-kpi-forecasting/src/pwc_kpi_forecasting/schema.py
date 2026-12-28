"""Workbook and forecasting data contracts."""

REQUIRED_OBSERVATION_COLUMNS = {
    "month_start",
    "fiscal_year",
    "fiscal_month",
    "months_to_fy_end",
    "calendar_month",
    "level",
    "node_id",
    "parent_node_id",
    "l1_firm",
    "l2_line_of_service",
    "l3_profit_centre",
    "l4_customer",
    "customer_sector",
    "kpi",
    "unit",
    "series_id",
    "budget_value",
    "budget_fy_total",
    "actual_value",
}

# What a Fabric source table must supply; everything else follows from the hierarchy and month.
SOURCE_OBSERVATION_COLUMNS = (
    "node_id",
    "kpi",
    "month_start",
    "actual_value",
    "budget_value",
    "budget_fy_total",
)
KPI_UNITS = {
    "Revenue": "EUR",
    "GrossMargin": "EUR",
    "ChargeableHours": "Hours",
    "Billings": "EUR",
    "Utilisation": "Ratio",
    "DebtorDays": "Days",
}

REQUIRED_HIERARCHY_COLUMNS = {"node_id", "parent_node_id", "level"}
# Only these columns cross from the restricted workbook to the training-readable root.
PUBLISHED_HIERARCHY_COLUMNS = (
    "node_id",
    "parent_node_id",
    "level",
    "l1_firm",
    "l2_line_of_service",
    "l3_profit_centre",
    "l4_customer",
    "customer_sector",
)
REQUIRED_KPI_METADATA_COLUMNS = {"kpi", "unit"}
PUBLISHED_KPI_METADATA_COLUMNS = ("kpi", "unit", "parent_aggregation")
ADDITIVE_KPIS = {"Revenue", "GrossMargin", "ChargeableHours", "Billings"}
WEIGHTED_KPIS = {"Utilisation", "DebtorDays"}
ALL_KPIS = ADDITIVE_KPIS | WEIGHTED_KPIS
EXPECTED_PARTITIONS = {
    "train": "Train",
    "validation": "Validation",
    "test": "Test",
    "score": "Score",
    "holdout_truth": "FY2027 Holdout Truth",
    "hierarchy": "Hierarchy",
    "kpi_metadata": "KPI Metadata",
}
LAST_CLOSED_MONTH = "2026-11-01"
