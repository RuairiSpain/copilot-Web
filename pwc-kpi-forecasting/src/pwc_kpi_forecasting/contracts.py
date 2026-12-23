"""Versioned, as-of financial contracts shared by batch and notification code."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from pwc_kpi_forecasting.schema import KPI_UNITS

KPI = Literal["Revenue", "GrossMargin", "ChargeableHours", "Billings", "Utilisation", "DebtorDays"]

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
ADDRESS_PATTERN = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    rf"@(?:{_LABEL}\.)+{_LABEL}"
)


def _printable(value: str) -> str:
    # Identifiers reach email, logs and queues; line breaks and controls must not.
    if not value.strip() or not value.isprintable():
        raise ValueError("Identifiers must be nonblank printable text")
    return value


NodeId = Annotated[str, Field(min_length=1), AfterValidator(_printable)]


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class RunState(StrEnum):
    REQUESTED = "requested"
    RUNNING = "running"
    VALIDATED = "validated"
    ARCHIVED = "archived"
    COMMITTED = "committed"
    FAILED = "failed"


class Snapshot(Contract):
    schema_version: Literal[1] = 1
    snapshot_id: UUID
    available_at: datetime
    closed_month: date
    hierarchy_version: str = Field(min_length=1)
    source_versions: dict[str, str] = Field(min_length=1)
    manifest_uri: str = Field(min_length=1)

    @model_validator(mode="after")
    def valid_time(self) -> "Snapshot":
        if self.available_at.tzinfo is None:
            raise ValueError("available_at must be timezone aware")
        if self.closed_month.day != 1:
            raise ValueError("closed_month must be month start")
        return self


class RunManifest(Contract):
    schema_version: Literal[1] = 1
    run_id: UUID
    environment: Literal["dev", "stage", "prod"]
    forecast_origin: datetime
    snapshot: Snapshot
    code_version: str = Field(min_length=1)
    config_version: str = Field(min_length=1)
    model_versions: dict[KPI, str] = Field(min_length=6, max_length=6)
    state: RunState = RunState.REQUESTED
    expected_forecast_rows: int = Field(gt=0)
    actual_forecast_rows: int = Field(default=0, ge=0)
    archive_receipt_uri: str | None = None

    @model_validator(mode="after")
    def valid_run(self) -> "RunManifest":
        if self.forecast_origin.tzinfo is None:
            raise ValueError("forecast_origin must be timezone aware")
        if self.snapshot.available_at > self.forecast_origin:
            raise ValueError("Snapshot was not available at forecast origin")
        if any(not version.strip() for version in self.model_versions.values()):
            raise ValueError("Model versions must not be empty")
        if self.state in {RunState.VALIDATED, RunState.ARCHIVED, RunState.COMMITTED}:
            if self.actual_forecast_rows != self.expected_forecast_rows:
                raise ValueError("Incomplete forecast coverage")
        if self.state in {RunState.ARCHIVED, RunState.COMMITTED} and not self.archive_receipt_uri:
            raise ValueError("Archived and committed runs require a verified archive receipt")
        return self

    def transition(
        self,
        state: RunState,
        *,
        actual_forecast_rows: int | None = None,
        archive_receipt_uri: str | None = None,
    ) -> "RunManifest":
        """Advance state; only that step's evidence may change, never run identity."""
        allowed = {
            RunState.REQUESTED: {RunState.RUNNING, RunState.FAILED},
            RunState.RUNNING: {RunState.VALIDATED, RunState.FAILED},
            RunState.VALIDATED: {RunState.ARCHIVED, RunState.FAILED},
            RunState.ARCHIVED: {RunState.COMMITTED, RunState.FAILED},
            RunState.COMMITTED: set(),
            RunState.FAILED: set(),
        }
        if state not in allowed[self.state]:
            raise ValueError(f"Invalid run transition: {self.state} -> {state}")
        updates: dict[str, object] = {"state": state}
        if actual_forecast_rows is not None:
            if state != RunState.VALIDATED:
                raise ValueError("Row counts are recorded only at validation")
            updates["actual_forecast_rows"] = actual_forecast_rows
        if archive_receipt_uri is not None:
            if state != RunState.ARCHIVED:
                raise ValueError("Archive receipts are recorded only at archival")
            updates["archive_receipt_uri"] = archive_receipt_uri
        return RunManifest.model_validate({**self.model_dump(), **updates})


class ForecastValue(Contract):
    schema_version: Literal[1] = 1
    run_id: UUID
    node_id: NodeId
    kpi: KPI
    month_start: date
    forecast_origin: datetime
    forecast_value: Decimal
    model_version: str = Field(min_length=1)
    fallback_reason: str | None = None

    @model_validator(mode="after")
    def valid_value(self) -> "ForecastValue":
        if self.month_start.day != 1:
            raise ValueError("month_start must be the first day of a month")
        if self.forecast_origin.tzinfo is None:
            raise ValueError("forecast_origin must be timezone aware")
        if self.kpi == "Utilisation" and not Decimal(0) <= self.forecast_value <= Decimal(1):
            raise ValueError("Utilisation forecasts must be in [0,1]")
        return self


class Threshold(Contract):
    kind: Literal["percentage", "absolute", "percentage_points"] = "percentage"
    value: Decimal = Field(ge=0)
    direction: Literal["above", "below", "either"] = "either"
    minimum_absolute_delta: Decimal = Field(default=Decimal(0), ge=0)


class Comparison(Contract):
    actual: Decimal
    expected: Decimal
    delta: Decimal
    percentage_change: Decimal | None
    breached: bool
    reason: Literal[
        "threshold_exceeded",
        "zero_expected_deviation",
        "within_threshold",
        "undefined_percentage",
    ]

    @model_validator(mode="after")
    def consistent_numbers(self) -> "Comparison":
        if self.delta != self.actual - self.expected:
            raise ValueError("Comparison delta does not match actual minus expected")
        expected_percentage = self.delta / abs(self.expected) * 100 if self.expected != 0 else None
        if self.percentage_change != expected_percentage:
            raise ValueError("Comparison percentage is inconsistent")
        return self


def compare_values(actual: Decimal, expected: Decimal, rule: Threshold) -> Comparison:
    if not actual.is_finite() or not expected.is_finite():
        raise ValueError("Comparison values must be finite")
    delta = actual - expected
    percent = delta / abs(expected) * 100 if expected != 0 else None
    measure = (
        percent
        if rule.kind == "percentage"
        else delta * 100
        if rule.kind == "percentage_points"
        else delta
    )
    material = abs(delta) >= rule.minimum_absolute_delta and (
        rule.direction == "either"
        or (rule.direction == "above" and delta > 0)
        or (rule.direction == "below" and delta < 0)
    )
    if measure is None:
        # Any movement away from zero exceeds every finite percentage.
        breached = material and delta != 0
        reason = (
            "zero_expected_deviation"
            if breached
            else "undefined_percentage"
            if delta == 0
            else "within_threshold"
        )
    else:
        breached = material and abs(measure) > rule.value
        reason = "threshold_exceeded" if breached else "within_threshold"
    return Comparison(
        actual=actual,
        expected=expected,
        delta=delta,
        percentage_change=percent,
        breached=breached,
        reason=reason,
    )


def format_value(kpi: str, value: float | Decimal) -> str:
    unit = KPI_UNITS[kpi]
    if unit == "Ratio":
        return f"{value * 100:,.1f}%"
    if unit == "Days":
        return f"{value:,.1f} days"
    return f"{value:,.0f} {unit}"


def latest_pre_actual_forecasts(
    candidates: list[ForecastValue],
    *,
    actual_available_at: datetime,
    committed_at: dict[UUID, datetime],
) -> list[ForecastValue]:
    """Return forecasts at the latest origin that was made and committed before the actual.

    More than one result means the origin is ambiguous and must not be chosen silently.
    """
    eligible = [
        row
        for row in candidates
        if row.run_id in committed_at
        and row.forecast_origin <= committed_at[row.run_id] < actual_available_at
    ]
    latest = max((row.forecast_origin for row in eligible), default=None)
    return [row for row in eligible if row.forecast_origin == latest]


def select_pre_actual_forecast(
    forecasts: list[ForecastValue],
    *,
    node_id: str,
    kpi: KPI,
    month_start: date,
    actual_available_at: datetime,
    committed_at: dict[UUID, datetime],
) -> ForecastValue | None:
    """Select the one forecast that was genuinely available before actual publication."""
    if actual_available_at.tzinfo is None or any(
        value.tzinfo is None for value in committed_at.values()
    ):
        raise ValueError("Actual and commit timestamps must be timezone aware")
    selected = latest_pre_actual_forecasts(
        [
            row
            for row in forecasts
            if row.node_id == node_id and row.kpi == kpi and row.month_start == month_start
        ],
        actual_available_at=actual_available_at,
        committed_at=committed_at,
    )
    if len(selected) > 1:
        raise ValueError("Multiple forecasts share the latest eligible origin")
    return selected[0] if selected else None


def utc_now() -> datetime:
    return datetime.now(UTC)
