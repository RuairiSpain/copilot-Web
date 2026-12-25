"""Generate a deterministic synthetic workbook without customer or financial data."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from openpyxl import Workbook

LINES = ("INS", "DEA", "TAX", "CON", "ACC")
KPIS = {
    "Revenue": ("EUR", "sum"),
    "GrossMargin": ("EUR", "sum"),
    "ChargeableHours": ("Hours", "sum"),
    "Billings": ("EUR", "sum"),
    "Utilisation": ("Ratio", "weighted_available_hours"),
    "DebtorDays": ("Days", "weighted_revenue"),
}
OBSERVATION_COLUMNS = (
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
)


@dataclass(frozen=True)
class Node:
    node_id: str
    parent_node_id: str | None
    level: str
    line: str | None = None
    profit_centre: str | None = None
    customer: str | None = None


def _hierarchy(profit_centres_per_line: int, customers_per_centre: int) -> list[Node]:
    nodes = [Node("FIRM", None, "L1")]
    customer_number = 0
    for line in LINES:
        nodes.append(Node(line, "FIRM", "L2", line))
        for pc_number in range(1, profit_centres_per_line + 1):
            pc = f"{line}-PC{pc_number:02d}"
            nodes.append(Node(pc, line, "L3", line, pc))
            for _ in range(customers_per_centre):
                customer_number += 1
                customer = f"CUST{customer_number:04d}"
                nodes.append(Node(customer, pc, "L4", line, pc, customer))
    return nodes


def _leaf_values(customer_number: int, month: int | None) -> tuple[float, ...]:
    """Return revenue, margin, hours, billings, available hours and debtor-days numerator."""
    revenue = 5000.0 + (customer_number % 73) * 55
    available = 100.0 + customer_number % 31
    utilisation = 0.55 + (customer_number % 20) / 100
    debtor_days = 25.0 + customer_number % 35
    if month is not None:
        revenue *= (1 + (month % 12 - 5) * 0.012) * (1 + month * 0.001)
        utilisation += (month % 7 - 3) * 0.003
        debtor_days += (month % 9 - 4) * 0.4
    return (
        revenue,
        revenue * (0.32 + (customer_number % 7) * 0.01),
        available * utilisation,
        revenue * (0.92 + (customer_number % 9) * 0.01),
        available,
        debtor_days * revenue,
    )


def _totals(nodes: list[Node], month: int | None) -> dict[str, list[float]]:
    totals = {node.node_id: [0.0] * 6 for node in nodes}
    for node in nodes:
        if node.level != "L4":
            continue
        values = _leaf_values(int(node.node_id[4:]), month)
        for node_id in (node.node_id, node.profit_centre, node.line, "FIRM"):
            target = totals[node_id]
            for index, value in enumerate(values):
                target[index] += value
    return totals


def _kpi_values(totals: list[float]) -> dict[str, float]:
    revenue, margin, hours, billings, available, debt_numerator = totals
    return {
        "Revenue": revenue,
        "GrossMargin": margin,
        "ChargeableHours": hours,
        "Billings": billings,
        "Utilisation": hours / available,
        "DebtorDays": debt_numerator / revenue,
    }


def generate_synthetic_workbook(
    output: str | Path,
    *,
    profit_centres_per_line: int = 10,
    customers_per_centre: int = 20,
) -> Path:
    """Write all seven sheets, refusing to overwrite an existing workbook."""
    if profit_centres_per_line < 1 or customers_per_centre < 1:
        raise ValueError("Hierarchy dimensions must be positive")
    output = Path(output)
    if output.suffix.lower() != ".xlsx":
        raise ValueError("Synthetic workbook output must have an .xlsx extension")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as handle:
        _write_workbook(handle, profit_centres_per_line, customers_per_centre)
    return output


def _write_workbook(
    handle: BinaryIO,
    profit_centres_per_line: int,
    customers_per_centre: int,
) -> None:
    nodes = _hierarchy(profit_centres_per_line, customers_per_centre)
    budget = {node_id: _kpi_values(values) for node_id, values in _totals(nodes, None).items()}
    workbook = Workbook(write_only=True)
    sheets = {
        name: workbook.create_sheet(name)
        for name in (
            "Train",
            "Validation",
            "Test",
            "Score",
            "FY2027 Holdout Truth",
        )
    }
    for sheet in sheets.values():
        sheet.append(OBSERVATION_COLUMNS)
    hierarchy = workbook.create_sheet("Hierarchy")
    hierarchy.append(
        (
            "node_id",
            "parent_node_id",
            "level",
            "l1_firm",
            "l2_line_of_service",
            "l3_profit_centre",
            "l4_customer",
        )
    )
    for node in nodes:
        hierarchy.append(
            (
                node.node_id,
                node.parent_node_id,
                node.level,
                "FIRM",
                node.line,
                node.profit_centre,
                node.customer,
            )
        )
    metadata = workbook.create_sheet("KPI Metadata")
    metadata.append(("kpi", "unit", "parent_aggregation"))
    for kpi, (unit, aggregation) in KPIS.items():
        metadata.append((kpi, unit, aggregation))

    for month_index in range(72):
        year = 2021 + (5 + month_index) // 12
        month = (5 + month_index) % 12 + 1
        date = datetime(year, month, 1)
        fiscal_month = (month - 6) % 12 + 1
        fiscal_year = year + (month >= 6)
        actuals = {
            node_id: _kpi_values(values) for node_id, values in _totals(nodes, month_index).items()
        }
        partition = (
            "Train"
            if month_index < 36
            else "Validation"
            if month_index < 48
            else "Test"
            if month_index < 60
            else "Score"
        )
        for node in nodes:
            for kpi, (unit, aggregation) in KPIS.items():
                monthly_budget = budget[node.node_id][kpi]
                annual_budget = monthly_budget * 12 if aggregation == "sum" else monthly_budget
                common = (
                    date,
                    fiscal_year,
                    fiscal_month,
                    12 - fiscal_month,
                    month,
                    node.level,
                    node.node_id,
                    node.parent_node_id,
                    "FIRM",
                    node.line,
                    node.profit_centre,
                    node.customer,
                    "Synthetic" if node.customer else None,
                    kpi,
                    unit,
                    f"{node.node_id}|{kpi}",
                    monthly_budget,
                    annual_budget,
                )
                actual = actuals[node.node_id][kpi]
                sheets[partition].append((*common, actual if month_index < 66 else None))
                if month_index >= 66:
                    sheets["FY2027 Holdout Truth"].append((*common, actual))

    workbook.save(handle)
