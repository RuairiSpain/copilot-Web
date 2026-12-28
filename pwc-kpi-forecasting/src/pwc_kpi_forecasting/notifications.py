"""Deterministic notification decisions; transport and authentication are separate adapters."""

import html
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from random import Random
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import UUID

from pydantic import Field, model_validator

from pwc_kpi_forecasting.contracts import (
    ADDRESS_PATTERN,
    KPI,
    Comparison,
    Contract,
    NodeId,
    format_value,
)
from pwc_kpi_forecasting.environment import NotificationSettings


class DeliveryState(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    PROCESSING = "processing"
    UNKNOWN = "provider_submission_unknown"
    ACCEPTED = "accepted"
    SUBMITTED = "submitted"
    RECONCILIATION_REQUIRED = "reconciliation_required"
    DELIVERED = "delivered"
    TRANSIENT_FAILURE = "transient_failure"
    PERMANENT_FAILURE = "permanent_failure"
    DEAD_LETTERED = "dead_lettered"
    SUPPRESSED = "suppressed"
    DISCARDED = "discarded"


class NotificationIntent(Contract):
    schema_version: Literal[1] = 1
    notification_id: UUID
    subscriber_id: UUID
    anomaly_id: UUID
    node_id: NodeId
    kpi: KPI
    alert_type: Literal["actual_vs_forecast", "forecast_revision", "data_quality"]
    origin: datetime
    comparison: Comparison
    template_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def aware_origin(self) -> "NotificationIntent":
        if self.origin.tzinfo is None:
            raise ValueError("Notification origin must be timezone aware")
        return self


class Recipient(Contract):
    subject_id: UUID
    email: str
    active: bool
    verified: bool

    @model_validator(mode="after")
    def valid_address(self) -> "Recipient":
        # Exactly one plain address: no display names, lists, comments or line breaks.
        if (
            len(self.email) > 254
            or self.email.find("@") > 64
            or not ADDRESS_PATTERN.fullmatch(self.email)
        ):
            raise ValueError("Invalid notification destination")
        return self


class RenderedEmail(Contract):
    subject: str
    html_body: str
    text_body: str
    template_mode: str


def authorize_delivery(
    intent: NotificationIntent,
    recipient: Recipient,
    allowed_node_kpis: set[tuple[str, str]],
    policy: NotificationSettings,
) -> None:
    if (
        intent.subscriber_id != recipient.subject_id
        or not recipient.active
        or not recipient.verified
    ):
        raise PermissionError("Notification recipient is not active and verified")
    if (intent.node_id, intent.kpi) not in allowed_node_kpis:
        raise PermissionError("Recipient no longer has access to this KPI/node")
    domain = recipient.email.rsplit("@", 1)[1].lower()
    if domain not in {value.lower() for value in policy.allowed_recipient_domains}:
        raise PermissionError("Notification destination domain is not approved")


def render_email(
    intent: NotificationIntent,
    recipient: Recipient,
    allowed_node_kpis: set[tuple[str, str]],
    policy: NotificationSettings,
    *,
    context: str | None = None,
    details: Mapping[str, str] | None = None,
) -> RenderedEmail:
    """``context`` explains the anomaly; ``details`` repeats the subscription that fired.

    Both appear only in financial_table mode.
    """
    authorize_delivery(intent, recipient, allowed_node_kpis, policy)
    if not policy.dashboard_base_url:
        raise ValueError("Dashboard URL is required for notification delivery")
    base = urlsplit(policy.dashboard_base_url)
    if base.scheme != "https" or not base.netloc or base.username or base.password or base.query:
        raise ValueError("Dashboard base must be an HTTPS URL without credentials or query")
    link = f"{policy.dashboard_base_url.rstrip('/')}/anomalies/{quote(str(intent.anomaly_id))}"
    # Minimal mode intentionally omits the KPI, node, threshold and financial values.
    subject = "Forecast notification available"
    text = f"A new forecast notification is available. Sign in to view it: {link}"
    body = (
        "<p>A new forecast notification is available.</p>"
        f'<a href="{html.escape(link, quote=True)}">Sign in to view</a>'
    )
    if policy.email_template_mode == "financial_table":
        if not policy.financial_email_approved:
            raise PermissionError("Financial email has not been approved")
        c = intent.comparison
        values = (
            ("KPI", intent.kpi),
            ("Node", intent.node_id),
            ("Actual", format_value(intent.kpi, c.actual)),
            ("Expected", format_value(intent.kpi, c.expected)),
            ("Delta", format_value(intent.kpi, c.delta)),
            (
                "Percentage change",
                (
                    f"{c.percentage_change:+,.1f}%"
                    if c.percentage_change is not None
                    else "Undefined"
                ),
            ),
            *(details or {}).items(),
        )
        # One line, so that the subject cannot carry a header.
        subject = f"KPI alert: {intent.kpi} for {intent.node_id}"
        if context:
            body = f"<p>{html.escape(context)}</p>" + body
            text = f"{context}\n\n{text}"
        body += (
            "<table>"
            + "".join(
                f'<tr><th align="left">{html.escape(label)}</th><td>{html.escape(value)}</td></tr>'
                for label, value in values
            )
            + "</table>"
        )
        text += "\n" + "\n".join(f"{label}: {value}" for label, value in values)
    return RenderedEmail(
        subject=subject,
        html_body=body,
        text_body=text,
        template_mode=policy.email_template_mode,
    )


def retry_delay(
    attempt: int,
    policy: NotificationSettings,
    *,
    retry_after_seconds: int | None = None,
    random: Random | None = None,
) -> float:
    if not 1 <= attempt < policy.max_attempts:
        raise ValueError("Retry budget exhausted or invalid attempt")
    if retry_after_seconds is not None and retry_after_seconds < 0:
        raise ValueError("Retry-After cannot be negative")
    ceiling = min(policy.retry_max_seconds, policy.retry_base_seconds * 2 ** (attempt - 1))
    jittered = (random or Random()).uniform(0, ceiling)
    # Honor provider backpressure even if it exceeds the normal jitter cap.
    return max(jittered, retry_after_seconds or 0)


def should_alert_dlq(
    count: int,
    oldest_age_minutes: Decimal,
    policy: NotificationSettings,
) -> bool:
    if count < 0 or oldest_age_minutes < 0 or not oldest_age_minutes.is_finite():
        raise ValueError("DLQ metrics must be finite and nonnegative")
    if policy.dlq_count_threshold is None or policy.dlq_oldest_age_minutes is None:
        raise ValueError("DLQ alert thresholds must be configured")
    return count > policy.dlq_count_threshold or (
        count > 0 and oldest_age_minutes >= policy.dlq_oldest_age_minutes
    )


def delivery_transition(
    current: DeliveryState, target: DeliveryState, *, confirmed_not_received: bool = False
) -> None:
    """An unknown submission may be repeated only when the provider confirms it has none."""
    allowed = {
        DeliveryState.PENDING: {DeliveryState.QUEUED, DeliveryState.SUPPRESSED},
        DeliveryState.QUEUED: {DeliveryState.PROCESSING, DeliveryState.SUPPRESSED},
        DeliveryState.PROCESSING: {
            DeliveryState.UNKNOWN,
            DeliveryState.ACCEPTED,
            DeliveryState.TRANSIENT_FAILURE,
            DeliveryState.PERMANENT_FAILURE,
            DeliveryState.SUPPRESSED,
        },
        DeliveryState.UNKNOWN: {
            DeliveryState.ACCEPTED,
            DeliveryState.SUBMITTED,
            DeliveryState.RECONCILIATION_REQUIRED,
            DeliveryState.DEAD_LETTERED,
        },
        DeliveryState.ACCEPTED: {
            DeliveryState.DELIVERED,
            DeliveryState.SUBMITTED,
            DeliveryState.RECONCILIATION_REQUIRED,
            DeliveryState.PERMANENT_FAILURE,
        },
        DeliveryState.SUBMITTED: {
            DeliveryState.PERMANENT_FAILURE,
            DeliveryState.RECONCILIATION_REQUIRED,
        },
        DeliveryState.RECONCILIATION_REQUIRED: {
            DeliveryState.SUBMITTED,
            DeliveryState.DEAD_LETTERED,
            DeliveryState.DISCARDED,
        },
        DeliveryState.TRANSIENT_FAILURE: {DeliveryState.QUEUED, DeliveryState.DEAD_LETTERED},
        DeliveryState.PERMANENT_FAILURE: {DeliveryState.DEAD_LETTERED},
        DeliveryState.DEAD_LETTERED: {DeliveryState.QUEUED, DeliveryState.DISCARDED},
        DeliveryState.DELIVERED: set(),
        DeliveryState.SUPPRESSED: set(),
        DeliveryState.DISCARDED: set(),
    }
    if confirmed_not_received:
        allowed[DeliveryState.UNKNOWN].add(DeliveryState.QUEUED)
    if target not in allowed[current]:
        raise ValueError(f"Invalid delivery transition: {current} -> {target}")
