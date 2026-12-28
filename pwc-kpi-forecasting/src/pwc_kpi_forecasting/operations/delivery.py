"""Send the queued emails, with retries, and move the hopeless ones to the dead letters."""

import html
import logging
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from random import Random
from uuid import uuid4

from pwc_kpi_forecasting.contracts import Threshold, compare_values, utc_now
from pwc_kpi_forecasting.environment import NotificationSettings
from pwc_kpi_forecasting.notifications import (
    DeliveryState,
    NotificationIntent,
    Recipient,
    RenderedEmail,
    render_email,
    retry_delay,
    should_alert_dlq,
)
from pwc_kpi_forecasting.operations.detection import to_decimal
from pwc_kpi_forecasting.operations.services import (
    AnomalyFacts,
    DeliveryReportQueue,
    EmailClient,
    Explainer,
)
from pwc_kpi_forecasting.operations.store import Message, Store, StoreConflict
from pwc_kpi_forecasting.schema import ADDITIVE_KPIS

LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 600
# The provider may register an operation shortly after it lost the answer.
UNKNOWN_GRACE = timedelta(seconds=60)
UNKNOWN_LIMIT = timedelta(hours=6)
QUEUE_LIMIT = timedelta(hours=24)

Clock = Callable[[], datetime]


class DeliveryError(RuntimeError):
    """Emails cannot be sent, and the run must fail so that operators notice."""


def require_delivery_settings(policy: NotificationSettings) -> None:
    for name in (
        "email_endpoint",
        "sender_address",
        "dashboard_base_url",
        "allowed_recipient_domains",
        "admin_recipients",
        "dlq_count_threshold",
        "dlq_oldest_age_minutes",
    ):
        if getattr(policy, name) in (None, "", []):
            raise ValueError(f"notifications.{name} is required to send email")


def _render(message: Message, policy: NotificationSettings, context: str | None) -> RenderedEmail:
    if not message.subscribed:
        raise PermissionError("The subscription was removed")
    intent = NotificationIntent(
        notification_id=message.notification_id,
        subscriber_id=message.user_id,
        anomaly_id=message.anomaly_id,
        node_id=message.node_id,
        kpi=message.kpi,
        alert_type="actual_vs_forecast",
        origin=message.forecast_origin,
        comparison=compare_values(
            to_decimal(message.kpi, message.actual),
            to_decimal(message.kpi, message.expected),
            Threshold(value=message.threshold_percent, direction=message.direction),
        ),
        template_version="v1",
    )
    recipient = Recipient(
        subject_id=message.user_id,
        email=message.email,
        active=message.active,
        # The address comes from Entra ID, and an administrator activated the person.
        verified=message.active,
    )
    allowed = {(message.node_id, message.kpi)} if message.permitted else set()
    return render_email(
        intent,
        recipient,
        allowed,
        policy,
        context=" ".join(filter(None, [context, message.explanation])),
        details={
            "Month": f"{message.month_start:%B %Y}",
            "Your alert": message.description,
            "Your threshold": f"{message.threshold_percent.normalize():f}% ({message.direction})",
        },
    )


class Courier:
    def __init__(
        self,
        store: Store,
        policy: NotificationSettings,
        email: EmailClient,
        explainer: Explainer | None,
        *,
        actor: str,
        budget_seconds: float,
        now: Clock = utc_now,
        sleep: Callable[[float], None] = time.sleep,
        random: Random | None = None,
        delivery_reports: DeliveryReportQueue | None = None,
    ) -> None:
        require_delivery_settings(policy)
        self.store = store
        self.policy = policy
        self.email = email
        self.explainer = explainer
        self.actor = actor
        self.now = now
        self.sleep = sleep
        self.random = random
        self.delivery_reports = delivery_reports
        self.deadline = now() + timedelta(seconds=budget_seconds)
        self.counts: Counter[str] = Counter()

    def run(self) -> dict[str, int]:
        """Work until the queue is empty or the time is used; the next run continues."""
        self.store.expire_leases(now=self.now(), actor=self.actor)
        self.confirm()
        try:
            self._send_queued()
            self.confirm()
        finally:
            self.alert_administrators()
        oldest = self.store.oldest_queued()
        if oldest and self.now() - oldest > QUEUE_LIMIT:
            raise DeliveryError("Emails have waited for more than a day")
        return dict(self.counts)

    def _send_queued(self) -> None:
        while self.now() < self.deadline:
            message = self.store.claim(
                now=self.now(), lease_seconds=LEASE_SECONDS, actor=self.actor
            )
            if message:
                self._deliver(message)
                continue
            due = self.store.next_due()
            if due is None or due > self.deadline:
                return
            self.sleep(max((due - self.now()).total_seconds(), 1.0))

    def _finish(self, message: Message, *states: DeliveryState, **details: object) -> None:
        self.store.move(message, *states, now=self.now(), actor=self.actor, **details)
        self.counts[str(states[-1])] += 1
        LOGGER.info(
            "Notification moved",
            extra={
                "event_code": f"notification_{states[-1]}",
                "notification_id": str(message.notification_id),
                "operation_id": str(message.operation_id),
            },
        )

    def _context(self, message: Message) -> str | None:
        """The LLM text of an anomaly is written once and shared by its recipients."""
        if message.context or not self.explainer:
            return message.context
        if self.policy.email_template_mode != "financial_table":
            return None
        level, deltas = self.store.child_deltas(message.node_id, message.kpi, message.month_start)
        actual, expected = Decimal(repr(message.actual)), Decimal(repr(message.expected))
        delta = actual - expected
        context = self.explainer(
            AnomalyFacts.build(
                kpi=message.kpi,
                level=level,
                month=f"{message.month_start:%B %Y}",
                delta=delta,
                percentage=delta / abs(expected) * 100 if expected else None,
                child_deltas=deltas,
                additive=message.kpi in ADDITIVE_KPIS,
            )
        )
        if context:
            self.store.set_context(message.anomaly_id, context)
        else:
            self.counts["without_llm_text"] += 1
        return context

    def _deliver(self, message: Message) -> None:
        state = DeliveryState
        if message.superseded:
            # The actual was restated: this email would report a wrong figure.
            return self._finish(message, state.PROCESSING, state.SUPPRESSED, reason="superseded")
        try:
            # Render before calling the LLM, so that a refused email costs nothing.
            _render(message, self.policy, None)
            try:
                context = self._context(message)
            except Exception:
                # The text is a courtesy; its absence must not hold back an alert.
                self.counts["without_llm_text"] += 1
                context = None
            email = _render(message, self.policy, context)
        except PermissionError:
            return self._finish(
                message, state.PROCESSING, state.SUPPRESSED, reason="not_authorised"
            )
        except ValueError:
            return self._finish(
                message,
                state.PROCESSING,
                state.PERMANENT_FAILURE,
                state.DEAD_LETTERED,
                reason="invalid_message",
            )
        result = self.email.send(message.operation_id, message.email, email)
        now = self.now()
        if result.kind == "accepted":
            self._finish(message, state.PROCESSING, state.ACCEPTED)
        elif result.kind == "unknown":
            self._finish(message, state.PROCESSING, state.UNKNOWN, reason=result.code)
        elif result.kind == "rejected":
            self._finish(
                message,
                state.PROCESSING,
                state.PERMANENT_FAILURE,
                state.DEAD_LETTERED,
                reason=result.code,
            )
        else:
            # Neither a shared rate limit nor a missing permission is the fault of this email.
            wait = timedelta(seconds=result.retry_after or 60)
            self._finish(
                message,
                state.PROCESSING,
                state.TRANSIENT_FAILURE,
                state.QUEUED,
                reason=result.code,
                retry_at=now + wait,
                refund_attempt=True,
            )
            if result.kind == "denied":
                raise DeliveryError("The email service refused the application")
            if now + wait >= self.deadline:
                self.deadline = now
            else:
                self.sleep(wait.total_seconds())

    def confirm(self) -> None:
        """Ask the provider about every submission whose end is not known."""
        state = DeliveryState
        now = self.now()
        if self.delivery_reports is not None:
            for report in self.delivery_reports.receive():
                message = self.store.find_operation(report.message_id)
                if message is None or message.email.lower() != report.recipient.lower():
                    self.delivery_reports.delete(report)
                    continue
                message_state = self.store.operation_state(report.message_id)
                if message_state is None:
                    self.delivery_reports.delete(report)
                    continue
                try:
                    if report.status == "Delivered":
                        if message_state == state.UNKNOWN:
                            self._finish(
                                message,
                                state.UNKNOWN,
                                state.SUBMITTED,
                                state.DELIVERED,
                                reason="recipient_delivery_report",
                            )
                        elif message_state == state.ACCEPTED:
                            self._finish(
                                message,
                                state.ACCEPTED,
                                state.SUBMITTED,
                                state.DELIVERED,
                                reason="recipient_delivery_report",
                            )
                        elif message_state == state.SUBMITTED:
                            self._finish(
                                message,
                                state.SUBMITTED,
                                state.DELIVERED,
                                reason="recipient_delivery_report",
                            )
                    elif report.status in {
                        "Failed",
                        "Bounced",
                        "Suppressed",
                        "Quarantined",
                        "FilteredSpam",
                    }:
                        if message_state == state.UNKNOWN:
                            self._finish(
                                message,
                                state.UNKNOWN,
                                state.DEAD_LETTERED,
                                reason=f"recipient_{report.status.lower()}",
                            )
                        elif message_state == state.ACCEPTED:
                            self._finish(
                                message,
                                state.ACCEPTED,
                                state.PERMANENT_FAILURE,
                                state.DEAD_LETTERED,
                                reason=f"recipient_{report.status.lower()}",
                            )
                        elif message_state == state.SUBMITTED:
                            self._finish(
                                message,
                                state.SUBMITTED,
                                state.PERMANENT_FAILURE,
                                state.DEAD_LETTERED,
                                reason=f"recipient_{report.status.lower()}",
                            )
                except (StoreConflict, ValueError):
                    continue
                self.delivery_reports.delete(report)

        def finish_if_current(message: Message, *states: DeliveryState, **details: object) -> bool:
            try:
                self._finish(message, *states, **details)
                return True
            except StoreConflict:
                # A concurrent weekly/hourly worker changed this notification first.
                return False

        for message in self.store.in_state(state.UNKNOWN, updated_before=now - UNKNOWN_GRACE):
            status = self.email.status(message.operation_id)
            if status == "missing":
                if message.attempts >= self.policy.max_attempts:
                    finish_if_current(
                        message, state.UNKNOWN, state.DEAD_LETTERED, reason="attempts_exhausted"
                    )
                    continue
                delay = retry_delay(message.attempts, self.policy, random=self.random)
                finish_if_current(
                    message,
                    state.UNKNOWN,
                    state.QUEUED,
                    reason="not_received",
                    retry_at=self.now() + timedelta(seconds=delay),
                    confirmed_not_received=True,
                )
            elif status == "delivered":
                finish_if_current(message, state.UNKNOWN, state.ACCEPTED, state.DELIVERED)
            elif status == "failed":
                finish_if_current(
                    message, state.UNKNOWN, state.DEAD_LETTERED, reason="provider_reported_failure"
                )
            elif status == "running":
                finish_if_current(message, state.UNKNOWN, state.SUBMITTED)
            elif now - message.updated_at > UNKNOWN_LIMIT:
                finish_if_current(
                    message, state.UNKNOWN, state.DEAD_LETTERED, reason="outcome_unknown"
                )
        for message in self.store.in_state(state.ACCEPTED, updated_before=now):
            status = self.email.status(message.operation_id)
            if status == "delivered":
                finish_if_current(message, state.ACCEPTED, state.DELIVERED)
            elif status == "failed":
                finish_if_current(
                    message,
                    state.ACCEPTED,
                    state.PERMANENT_FAILURE,
                    state.DEAD_LETTERED,
                    reason="provider_reported_failure",
                )
            elif status == "running":
                finish_if_current(message, state.ACCEPTED, state.SUBMITTED)

    def alert_administrators(self) -> bool:
        """Email the administrators about a backlog, at most once in each cooldown."""
        count, oldest = self.store.dead_letter_backlog()
        now = self.now()
        minutes = int((now - oldest).total_seconds() // 60) if oldest else 0
        if not should_alert_dlq(count, Decimal(max(minutes, 0)), self.policy):
            return False
        last = self.store.last_admin_alert()
        if last and now - last < timedelta(hours=max(self.policy.cooldown_hours, 1)):
            return False
        email = render_admin_alert(count, minutes, self.policy)
        reached = [
            self.email.send(uuid4(), address, email).kind == "accepted"
            for address in self.policy.admin_recipients
        ]
        if not any(reached):
            # The failure alert of the pipeline does not depend on the email service.
            raise DeliveryError("The dead-letter alert could not be sent")
        self.store.record_admin_alert(now=now, count=count, oldest_minutes=max(minutes, 0))
        self.counts["admin_alert"] += 1
        return True


def render_failure_report(
    environment: str, pipeline: str, step: str, pipeline_run: str
) -> RenderedEmail:
    text = (
        f"The step '{step}' of the Fabric pipeline {pipeline} failed in {environment}. "
        f"The last good forecasts stay available. Open run {pipeline_run} in the Fabric "
        "monitoring hub, correct the cause and start the pipeline again."
    )
    return RenderedEmail(
        subject=f"KPI {environment}: {pipeline} failed",
        text_body=text,
        html_body=f"<p>{html.escape(text)}</p>",
        template_mode="admin",
    )


def render_admin_alert(count: int, minutes: int, policy: NotificationSettings) -> RenderedEmail:
    """Counts only: the administrators may have no access to the KPIs themselves."""
    link = f"{policy.dashboard_base_url.rstrip('/')}/dead-letters"
    text = (
        f"{count} KPI notifications could not be delivered. The oldest has waited {minutes} "
        f"minutes. Retry or discard them here: {link}"
    )
    return RenderedEmail(
        subject=f"KPI notifications: {count} in the dead-letter queue",
        text_body=text,
        html_body=f"<p>{html.escape(text)}</p>",
        template_mode="admin",
    )
