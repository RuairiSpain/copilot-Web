"""Validated project configuration."""

import hashlib
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class KPIConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: str
    aggregation: Literal["sum", "weighted_available_hours", "weighted_revenue"]
    experiment: str
    numerator_kpi: str | None = None
    # Hierarchy level the models are fitted at. L4 is bottom-up, L3 or L2 middle-out, L1
    # top-down. Change it only after reviewing the result of the comparison job.
    training_level: Literal["L1", "L2", "L3", "L4"] = "L4"
    # Precision of the source values; defaults to the project-wide tolerance.
    rounding_unit: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_training_level(self) -> "KPIConfig":
        # Shares split a total. A ratio or a number of days has no total to split.
        if self.aggregation != "sum" and self.training_level != "L4":
            raise ValueError("Weighted KPIs can only be trained at customer level (L4)")
        return self


class TrainingConfig(BaseModel):
    """AutoML limits and the data rules around them; part of the frozen approach."""

    model_config = ConfigDict(extra="forbid")

    cv_folds: int = Field(default=3, ge=2, le=10)
    cv_step_months: int = Field(default=3, ge=1)
    minimum_training_months: int = Field(default=24, ge=1)
    minimum_customer_coverage: float = Field(default=0.9, ge=0, le=1)
    maximum_model_age_months: int = Field(default=3, ge=0)
    max_trials: int = Field(default=20, ge=1)
    max_concurrent_trials: int = Field(default=4, ge=1)
    timeout_minutes: int = Field(default=180, ge=15)
    trial_timeout_minutes: int = Field(default=30, ge=1)

    @model_validator(mode="after")
    def validate_limits(self) -> "TrainingConfig":
        if self.max_concurrent_trials > self.max_trials:
            raise ValueError("Concurrent trials cannot exceed total trials")
        if self.trial_timeout_minutes > self.timeout_minutes:
            raise ValueError("A trial cannot outlast its experiment")
        return self


class ForecastConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time_column: str = "month_start"
    target_column: str = "actual_value"
    series_id_column: str = "node_id"
    frequency: Literal["MS"] = "MS"
    forecast_horizon: int = Field(default=12, ge=1)
    primary_metric: str
    business_metric: Literal["wape"]
    fiscal_year_start_month: int = Field(default=6, ge=1, le=12)
    last_closed_month: str
    reconciliation_tolerance: float = Field(default=0.01, ge=0, allow_inf_nan=False)
    minimum_history_months: int = Field(default=12, ge=1)
    short_series_policy: str
    hierarchy_columns: list[str] = Field(min_length=4, max_length=4)
    kpis: dict[str, KPIConfig]
    training: TrainingConfig = Field(default_factory=TrainingConfig)

    @model_validator(mode="after")
    def validate_kpi_coverage(self) -> "ForecastConfig":
        required = {
            "Revenue",
            "GrossMargin",
            "ChargeableHours",
            "Billings",
            "Utilisation",
            "DebtorDays",
        }
        missing = required - self.kpis.keys()
        if missing:
            raise ValueError(f"Missing KPI configuration: {', '.join(sorted(missing))}")
        folds = (self.training.cv_folds - 1) * self.training.cv_step_months
        if self.training.minimum_training_months <= self.forecast_horizon + folds:
            raise ValueError("minimum_training_months must exceed the horizon plus all CV steps")
        return self

    def fingerprint(self) -> str:
        """Identify the approach, so a refit can prove it uses the approved one."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def rounding_units(self) -> dict[str, float]:
        return {
            name: self.reconciliation_tolerance if kpi.rounding_unit is None else kpi.rounding_unit
            for name, kpi in self.kpis.items()
        }


class BaselineWAPE(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget: float = Field(ge=0)
    seasonal_naive: float = Field(ge=0)


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: Literal["wape"]
    baseline_source: str
    baseline_comparison_tolerance: float | None = Field(default=None, ge=0)
    bias_limits: dict[str, tuple[float, float]] | None = None
    benchmarks: dict[str, dict[str, BaselineWAPE]]

    @model_validator(mode="after")
    def validate_benchmark_coverage(self) -> "EvaluationConfig":
        required_kpis = {
            "Billings",
            "ChargeableHours",
            "DebtorDays",
            "GrossMargin",
            "Revenue",
            "Utilisation",
        }
        levels = {"Firm", "Line of Service", "Profit Centre", "Customer"}
        if self.benchmarks.keys() != required_kpis:
            raise ValueError("Evaluation benchmarks must cover exactly the six configured KPIs")
        for kpi, values in self.benchmarks.items():
            if values.keys() != levels:
                raise ValueError(f"{kpi} benchmarks must cover all four hierarchy levels")
        return self


def load_config(path: str | Path) -> ForecastConfig:
    with Path(path).open(encoding="utf-8") as handle:
        content = yaml.safe_load(handle)
    if not isinstance(content, dict):
        raise ValueError("Forecasting configuration must be a YAML mapping")
    return ForecastConfig.model_validate(content)


def load_evaluation_config(path: str | Path) -> EvaluationConfig:
    with Path(path).open(encoding="utf-8") as handle:
        content = yaml.safe_load(handle)
    if not isinstance(content, dict):
        raise ValueError("Evaluation configuration must be a YAML mapping")
    return EvaluationConfig.model_validate(content)
