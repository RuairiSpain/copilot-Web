from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from pwc_kpi_forecasting.anomalies import ActualValue, Subscription, evaluate_actual_anomalies
from pwc_kpi_forecasting.contracts import ForecastValue, Threshold

NOW = datetime(2026, 12, 1, tzinfo=UTC)
MONTH = date(2026, 11, 1)


def _data():
    actual = ActualValue(
        event_id=uuid4(),
        node_id="pc",
        kpi="Revenue",
        month_start=MONTH,
        value=Decimal("125"),
        available_at=NOW,
    )
    subscription = Subscription(
        subscription_id=uuid4(),
        subscriber_id=uuid4(),
        node_id="pc",
        kpi="Revenue",
        enabled=True,
        threshold_version="1",
        threshold=Threshold(value=Decimal("10")),
    )
    forecast = ForecastValue(
        run_id=uuid4(),
        node_id="pc",
        kpi="Revenue",
        month_start=MONTH,
        forecast_origin=NOW - timedelta(days=14),
        forecast_value=Decimal("100"),
        model_version="v1",
    )
    return actual, subscription, forecast


def test_eligible_anomaly_is_stable_across_retries():
    actual, sub, forecast = _data()
    options = {
        "committed_at": {forecast.run_id: NOW - timedelta(days=13)},
        "permissions": {(sub.subscriber_id, sub.node_id, sub.kpi)},
    }
    first = evaluate_actual_anomalies([actual], [forecast], [sub], **options)
    second = evaluate_actual_anomalies([actual], [forecast], [sub], **options)
    assert len(first.anomalies) == 1
    assert first.anomalies[0].comparison.percentage_change == Decimal("25")
    assert first.anomalies[0].anomaly_id == second.anomalies[0].anomaly_id


def test_late_commit_and_revoked_permission_never_produce_notifications():
    actual, sub, forecast = _data()
    result = evaluate_actual_anomalies(
        [actual],
        [forecast],
        [sub],
        committed_at={forecast.run_id: NOW},
        permissions={(sub.subscriber_id, sub.node_id, sub.kpi)},
    )
    assert not result.anomalies and result.skipped[0].reason == "no_eligible_forecast"
    result = evaluate_actual_anomalies(
        [actual],
        [forecast],
        [sub],
        committed_at={forecast.run_id: NOW - timedelta(days=1)},
        permissions=set(),
    )
    assert not result.anomalies and result.skipped[0].reason == "unauthorized"


def test_zero_expected_alerts_and_ambiguous_origin_skips_only_that_key():
    actual, sub, forecast = _data()
    zero = forecast.model_copy(update={"forecast_value": Decimal(0)})
    permissions = {(sub.subscriber_id, sub.node_id, sub.kpi)}
    committed = NOW - timedelta(days=1)
    result = evaluate_actual_anomalies(
        [actual], [zero], [sub], committed_at={zero.run_id: committed}, permissions=permissions
    )
    assert result.anomalies[0].comparison.reason == "zero_expected_deviation"
    assert result.anomalies[0].comparison.percentage_change is None

    duplicate = forecast.model_copy(update={"run_id": uuid4()})
    other_actual = actual.model_copy(update={"event_id": uuid4(), "node_id": "other"})
    other_sub = sub.model_copy(update={"subscription_id": uuid4(), "node_id": "other"})
    other_forecast = forecast.model_copy(update={"node_id": "other"})
    result = evaluate_actual_anomalies(
        [actual, other_actual],
        [forecast, duplicate, other_forecast],
        [sub, other_sub],
        committed_at={forecast.run_id: committed, duplicate.run_id: committed},
        permissions=permissions | {(sub.subscriber_id, "other", sub.kpi)},
    )
    assert [item.reason for item in result.skipped] == ["ambiguous_forecast"]
    assert [item.node_id for item in result.anomalies] == ["other"]


def test_closed_actual_is_rejected_if_published_before_month_end():
    actual, _, _ = _data()
    with pytest.raises(ValueError, match="before month end"):
        ActualValue.model_validate(
            {
                **actual.model_dump(),
                "available_at": NOW - timedelta(days=1),
            }
        )
