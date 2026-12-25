"""Evaluate authorized subscriptions against committed pre-actual forecasts."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from pwc_kpi_forecasting.contracts import (
    KPI,
    Comparison,
    Contract,
    ForecastValue,
    NodeId,
    Threshold,
    compare_values,
    latest_pre_actual_forecasts,
)


class ActualValue(Contract):
    event_id: UUID
    node_id: NodeId
    kpi: KPI
    month_start: date
    value: Decimal
    available_at: datetime

    @model_validator(mode="after")
    def valid_dates(self) -> "ActualValue":
        if self.month_start.day != 1 or self.available_at.tzinfo is None:
            raise ValueError("Actual month must start on day one and availability must be aware")
        next_month = (
            date(self.month_start.year + 1, 1, 1)
            if self.month_start.month == 12
            else date(self.month_start.year, self.month_start.month + 1, 1)
        )
        if self.available_at.astimezone(UTC).date() < next_month:
            raise ValueError("Actuals must not be published as closed before month end")
        return self


class Subscription(Contract):
    subscription_id: UUID
    subscriber_id: UUID
    node_id: NodeId
    kpi: KPI
    enabled: bool
    threshold_version: str = Field(min_length=1)
    threshold: Threshold


class Anomaly(Contract):
    anomaly_id: UUID
    subscription_id: UUID
    subscriber_id: UUID
    actual_event_id: UUID
    forecast_run_id: UUID
    node_id: NodeId
    kpi: KPI
    month_start: date
    forecast_origin: datetime
    threshold_version: str
    comparison: Comparison


class EvaluationSkip(Contract):
    subscription_id: UUID
    actual_event_id: UUID
    reason: Literal[
        "disabled",
        "unauthorized",
        "no_eligible_forecast",
        "ambiguous_forecast",
        "undefined_percentage",
        "within_threshold",
    ]


class AnomalyEvaluation(Contract):
    anomalies: list[Anomaly]
    skipped: list[EvaluationSkip]


def evaluate_actual_anomalies(
    actuals: list[ActualValue],
    forecasts: list[ForecastValue],
    subscriptions: list[Subscription],
    *,
    committed_at: dict[UUID, datetime],
    permissions: set[tuple[UUID, str, str]],
) -> AnomalyEvaluation:
    """Evaluate exact subscriptions, requiring origin *and commit* before actual availability.

    Permissions and commit timestamps must come from trusted services; this pure
    function is not an authorization boundary or durable event store.
    """
    if len({item.event_id for item in actuals}) != len(actuals):
        raise ValueError("Actual event IDs must be unique")
    if len({item.subscription_id for item in subscriptions}) != len(subscriptions):
        raise ValueError("Subscription IDs must be unique")
    if any(value.tzinfo is None for value in committed_at.values()):
        raise ValueError("Run commit timestamps must be timezone aware")
    matching = {}
    for subscription in subscriptions:
        matching.setdefault((subscription.node_id, subscription.kpi), []).append(subscription)
    forecast_index = {}
    for forecast in forecasts:
        forecast_index.setdefault(
            (forecast.node_id, forecast.kpi, forecast.month_start), []
        ).append(forecast)
    anomalies = []
    skipped = []
    for actual in actuals:
        value = actual.value
        selected = latest_pre_actual_forecasts(
            forecast_index.get((actual.node_id, actual.kpi, actual.month_start), []),
            actual_available_at=actual.available_at,
            committed_at=committed_at,
        )
        for subscription in matching.get((actual.node_id, actual.kpi), []):
            reason = None
            if not subscription.enabled:
                reason = "disabled"
            elif (subscription.subscriber_id, actual.node_id, actual.kpi) not in permissions:
                reason = "unauthorized"
            elif not selected:
                reason = "no_eligible_forecast"
            elif len(selected) > 1:
                # One bad key must not stop alerts for every other subscriber.
                reason = "ambiguous_forecast"
            if reason:
                skipped.append(
                    EvaluationSkip(
                        subscription_id=subscription.subscription_id,
                        actual_event_id=actual.event_id,
                        reason=reason,
                    )
                )
                continue
            forecast = selected[0]
            comparison = compare_values(value, forecast.forecast_value, subscription.threshold)
            if not comparison.breached:
                skipped.append(
                    EvaluationSkip(
                        subscription_id=subscription.subscription_id,
                        actual_event_id=actual.event_id,
                        reason=comparison.reason,
                    )
                )
                continue
            event_key = (
                f"{actual.event_id}:{forecast.run_id}:"
                f"{subscription.subscription_id}:{subscription.threshold_version}"
            )
            anomalies.append(
                Anomaly(
                    anomaly_id=uuid5(subscription.subscription_id, event_key),
                    subscription_id=subscription.subscription_id,
                    subscriber_id=subscription.subscriber_id,
                    actual_event_id=actual.event_id,
                    forecast_run_id=forecast.run_id,
                    node_id=actual.node_id,
                    kpi=actual.kpi,
                    month_start=actual.month_start,
                    forecast_origin=forecast.forecast_origin,
                    threshold_version=subscription.threshold_version,
                    comparison=comparison,
                )
            )
    return AnomalyEvaluation(anomalies=anomalies, skipped=skipped)
