"""Compare new actuals with the forecast made before them and explain the differences."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

import pandas as pd

from pwc_kpi_forecasting.anomalies import ActualValue, Subscription, evaluate_actual_anomalies
from pwc_kpi_forecasting.contracts import Comparison, ForecastValue, Threshold, format_value
from pwc_kpi_forecasting.schema import ADDITIVE_KPIS

# The organisation-wide thresholds are evaluated like the subscriptions of this person.
ORGANISATION = UUID(int=0)
MAXIMUM_DRIVERS = 3


@dataclass(frozen=True)
class UserSubscription:
    rule: Subscription
    description: str
    # Whether the access roles of the person cover this series now.
    permitted: bool


@dataclass(frozen=True)
class DetectedAnomaly:
    anomaly_id: UUID
    run_id: str
    node_id: str
    kpi: str
    month_start: pd.Timestamp
    comparison: Comparison
    organisation_wide: bool
    explanation: str
    forecast_origin: datetime


@dataclass(frozen=True)
class PendingNotification:
    notification_id: UUID
    anomaly_id: UUID
    subscription: UserSubscription


@dataclass(frozen=True)
class Detection:
    anomalies: list[DetectedAnomaly]
    notifications: list[PendingNotification]
    changed: list[tuple[str, str, pd.Timestamp]]
    without_forecast: int


def to_decimal(kpi: str, value: float) -> Decimal:
    # Aggregation can leave a ratio a rounding error above one.
    return Decimal(repr(round(float(value), 12) if kpi == "Utilisation" else float(value)))


def explain(
    kpi: str,
    node_id: str,
    month: pd.Timestamp,
    comparison: Comparison,
    children: pd.DataFrame,
) -> str:
    """State the difference and the children that moved most. No model is involved."""
    percentage = comparison.percentage_change
    size = "far" if percentage is None else f"{abs(percentage):,.1f}%"
    direction = "above" if comparison.delta > 0 else "below"
    actual = format_value(kpi, float(comparison.actual))
    expected = format_value(kpi, float(comparison.expected))
    text = (
        f"{kpi} for {node_id} in {month:%B %Y} was {actual}, "
        f"{size} {direction} the forecast of {expected}."
    )
    deltas = (children["actual"] - children["expected"]).dropna()
    if kpi in ADDITIVE_KPIS:
        # Only children that pushed in the direction of the total explain it.
        deltas = deltas[deltas.gt(0) == (comparison.delta > 0)]
    deltas = deltas[deltas.ne(0)]
    top = deltas.loc[deltas.abs().sort_values(ascending=False).index[:MAXIMUM_DRIVERS]]
    parts = []
    for name, delta in zip(children.loc[top.index, "node_id"], top, strict=True):
        sign = "+" if delta > 0 else "-"
        parts.append(f"{name} ({sign}{format_value(kpi, abs(delta))})")
    if parts:
        text += f" Largest differences below it: {', '.join(parts)}."
    return text[:1000]


def _organisation_rules(
    series: pd.DataFrame, levels: Mapping[str, str], thresholds: Mapping[str, Sequence[float]]
) -> list[Subscription]:
    return [
        Subscription(
            subscription_id=uuid5(NAMESPACE_URL, f"organisation|{node}|{kpi}"),
            subscriber_id=ORGANISATION,
            node_id=node,
            kpi=kpi,
            enabled=True,
            threshold_version="organisation",
            threshold=Threshold(value=Decimal(str(thresholds[kpi][int(levels[node][1]) - 1]))),
        )
        for node, kpi in series.drop_duplicates().itertuples(index=False)
        if node in levels and kpi in thresholds
    ]


def detect(
    events: pd.DataFrame,
    matches: pd.DataFrame,
    points: pd.DataFrame,
    hierarchy: pd.DataFrame,
    *,
    thresholds: Mapping[str, Sequence[float]],
    subscriptions: Sequence[UserSubscription],
) -> Detection:
    """``matches`` pairs each event with the latest forecast committed before it.

    ``points`` holds the actual and expected values of every series, for the explanation.
    """
    present = events[events["actual_value"].notna()]
    matches = matches[matches["event_id"].isin(present["event_id"])]
    levels = dict(zip(hierarchy["node_id"], hierarchy["level"], strict=True))
    actuals = [
        ActualValue(
            event_id=UUID(row.event_id),
            node_id=row.node_id,
            kpi=row.kpi,
            month_start=row.month_start.date(),
            value=to_decimal(row.kpi, row.actual_value),
            available_at=row.available_at.to_pydatetime(),
        )
        for row in matches.drop_duplicates("event_id").itertuples()
    ]
    runs = {name: uuid5(NAMESPACE_URL, name) for name in matches["run_id"].unique()}
    forecasts = [
        ForecastValue(
            run_id=runs[row.run_id],
            node_id=row.node_id,
            kpi=row.kpi,
            month_start=row.month_start.date(),
            forecast_origin=row.forecast_origin.to_pydatetime(),
            forecast_value=to_decimal(row.kpi, row.forecast_value),
            model_version=row.model_version,
        )
        for row in matches.itertuples()
    ]
    committed = {
        runs[name]: value.to_pydatetime()
        for name, value in matches.groupby("run_id")["committed_at"].first().items()
    }
    organisation = _organisation_rules(matches[["node_id", "kpi"]], levels, thresholds)
    people = {item.rule.subscription_id: item for item in subscriptions}
    permissions = {(ORGANISATION, rule.node_id, rule.kpi) for rule in organisation} | {
        (item.rule.subscriber_id, item.rule.node_id, item.rule.kpi)
        for item in subscriptions
        if item.permitted
    }
    result = evaluate_actual_anomalies(
        actuals,
        forecasts,
        [*organisation, *(item.rule for item in subscriptions)],
        committed_at=committed,
        permissions=permissions,
    )

    # Several people can follow one series: they share the anomaly, not the notification.
    grouped: dict[UUID, list] = {}
    for item in result.anomalies:
        key = uuid5(item.actual_event_id, str(item.forecast_run_id))
        grouped.setdefault(key, []).append(item)
    months = {pd.Timestamp(item.month_start) for item in result.anomalies}
    points = points[points["month_start"].isin(months) & points["expected"].notna()]
    parents = hierarchy.set_index("node_id")["parent_node_id"]
    points = points.assign(parent=points["node_id"].map(parents))
    children = dict(tuple(points.groupby(["parent", "kpi", "month_start"])))
    names = {identifier: name for name, identifier in runs.items()}
    anomalies, notifications = [], []
    for anomaly_id, items in grouped.items():
        first = items[0]
        month = pd.Timestamp(first.month_start)
        below = children.get((first.node_id, first.kpi, month), points.iloc[0:0])
        anomalies.append(
            DetectedAnomaly(
                anomaly_id=anomaly_id,
                run_id=names[first.forecast_run_id],
                node_id=first.node_id,
                kpi=first.kpi,
                month_start=month,
                comparison=first.comparison,
                organisation_wide=any(item.subscriber_id == ORGANISATION for item in items),
                explanation=explain(first.kpi, first.node_id, month, first.comparison, below),
                forecast_origin=first.forecast_origin,
            )
        )
        notifications += [
            PendingNotification(item.anomaly_id, anomaly_id, people[item.subscription_id])
            for item in items
            if item.subscriber_id != ORGANISATION
        ]
    return Detection(
        anomalies=anomalies,
        notifications=notifications,
        changed=list(events[["node_id", "kpi", "month_start"]].itertuples(index=False, name=None)),
        without_forecast=len(present) - len(actuals),
    )
